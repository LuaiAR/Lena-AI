"""P02 - control plane: durable scheduled work on the P01 job queue.

Routes scheduled instructions (and, later, authorized event sources) through
``schedules`` -> deduplicated ``occurrences`` -> durable ``jobs`` (see
``core.goals_db``), so a dispatch survives restarts and a crash between
scheduling and dispatch can neither lose nor duplicate side effects
(occurrence_key uniqueness). Shares the P01 ``JobEngine`` lifecycle
(migration + stale-lease recovery); this module adds the execution loop,
bounded retries, a turn-idle admission gate, cancellation and clean shutdown.

No llama-server calls beyond ``bot.process_stream``: tests drive the loop
with a fake bot, so no GPU/VRAM is needed.
"""
import asyncio
import json
import time
from datetime import datetime, timedelta
from pathlib import Path

from loguru import logger

from agent import background
from agent.goals import JobEngine
from core.config import settings
from core.goals_db import GoalsDB, JobError
from skills.base import BaseSkill, SkillResult, SkillResultStatus as Status
from skills.file_tools import tool, S, ok

WORKER = "control-plane"
SCHED_LOOP_INTERVAL = 5.0
MAX_ATTEMPTS = 3
KINDS = ("scheduled.run",)


def parse_when(when):
    """Resolve a 'when' value to a POSIX epoch.

    ISO datetimes (what the legacy scheduler accepted) keep their exact
    semantics; naive values are local wall time. 'HH:MM' is a convenience
    addition: today locally, or tomorrow if already past.
    """
    text = str(when or "").strip()
    if not text:
        raise ValueError("empty 'when'")
    try:
        naive = datetime.fromisoformat(text)
    except ValueError:
        try:
            t = datetime.strptime(text, "%H:%M")
        except ValueError:
            raise ValueError(f"unparsable 'when': {when!r}") from None
        now = datetime.now()
        naive = t.replace(year=now.year, month=now.month, day=now.day)
        if naive <= now:
            naive += timedelta(days=1)
    return naive.timestamp()


class ControlPlane:
    """Durable scheduler/worker. One instance per orchestrator.

    ``idle`` (callable -> bool) is the admission gate: while it returns
    False no new job is claimed, so scheduled work never competes with a
    user turn for the single GPU lane.
    """

    def __init__(self, bot, db=None, *, idle=None, loop_interval=SCHED_LOOP_INTERVAL,
                 max_attempts=MAX_ATTEMPTS, scheduler_json=None):
        self.bot = bot
        self.db = db or GoalsDB()
        self.engine = JobEngine(self.db)
        self.idle = idle
        self.loop_interval = loop_interval
        self.max_attempts = max_attempts
        self.scheduler_json = Path(scheduler_json) if scheduler_json else None
        self.speaker = None          # wired to pipeline.speak in main, like legacy
        self.reviews = set()         # background.Run.defer expects this
        self.task = None
        self._closed = False
        self._running = {}           # job_id -> asyncio.Task
        self.imported = 0

    # ---- lifecycle ---------------------------------------------------------
    async def start(self):
        await self.engine.start()                    # migrate + lease recovery
        self.imported = await asyncio.to_thread(self.import_legacy)
        if self.imported:
            logger.info("P02 imported {} legacy schedule(s)", self.imported)
        if self.task is None and not self._closed:
            self.task = asyncio.create_task(self.loop())

    async def close(self):
        """Clean shutdown: stop claiming, cancel in-flight runs, then
        checkpoint every job we owned back to 'queued' (which also releases
        its lease), so the next start re-dispatches instead of losing work."""
        self._closed = True
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None
        owned = list(self._running)
        for t in list(self._running.values()):
            t.cancel()
        if self._running:
            await asyncio.gather(*self._running.values(), return_exceptions=True)
        for job_id in owned:
            try:
                self.db.transition(job_id, "queued", reason="shutdown checkpoint")
            except JobError:
                pass                                 # already terminal: nothing to checkpoint
        for t in list(self.reviews):
            t.cancel()
        await self.engine.close()

    # ---- legacy import -----------------------------------------------------
    def import_legacy(self):
        """Import data/scheduled.json (legacy Scheduler file) into durable
        schedules, exactly once. Idempotent via source_id='legacy:<id>'
        (INSERT OR IGNORE); the legacy file is never modified or removed."""
        path = self.scheduler_json or (Path(settings.DATA_DIR) / "scheduled.json")
        if not path.exists():
            return 0
        try:
            rows = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError) as e:
            logger.warning("P02 legacy scheduled.json unreadable: {}", e)
            return 0
        n = 0
        for i, r in enumerate(rows if isinstance(rows, list) else []):
            try:
                sid = self.db.add_schedule(
                    instruction=r["instruction"], due_ts=float(r["next"]),
                    every_secs=float(r["every"]) if r.get("every") else None,
                    speak=bool(r.get("speak", False)), source="legacy",
                    source_id=f"legacy:{r.get('id', i)}")
                n += 1 if sid else 0
            except (KeyError, TypeError, ValueError, JobError) as e:
                logger.warning("P02 skipping bad legacy schedule entry: {}", e)
        return n

    # ---- loop --------------------------------------------------------------
    async def loop(self):
        while not self._closed:
            try:
                created = await asyncio.to_thread(self.db.enqueue_due, time.time())
                if created:
                    logger.info("P02 dispatched {} due occurrence(s)", len(created))
                job = await asyncio.to_thread(self._claim_next)
                if job is not None:
                    self._running[job["id"]] = asyncio.create_task(self._run(job))
            except JobError:
                logger.exception("P02 control plane refused (schema guard)")
                raise
            except Exception:
                logger.exception("P02 control plane loop failed")
            await asyncio.sleep(self.loop_interval)

    def _claim_next(self):
        """Admission gate + atomic claim. None when the lane is busy or no
        scheduled job is queued."""
        from .missions import paused
        if paused() or self._closed or (self.idle and not self.idle()):
            return None
        return self.db.claim(WORKER, kinds=KINDS)

    # ---- execution ---------------------------------------------------------
    async def _run(self, job):
        job_id = job["id"]
        args = await asyncio.to_thread(self.db.job_arguments, job_id)
        occurrence_key = args.get("occurrence_key")
        if occurrence_key:
            await asyncio.to_thread(self.db.mark_occurrence, occurrence_key, "dispatched")
        try:
            reply = await self._execute(job, args)
            await asyncio.to_thread(self._finish, job_id, reply)
            if args.get("speak") and self.speaker and reply.strip():
                asyncio.get_running_loop().create_task(self._speak(reply))
        except asyncio.CancelledError:
            raise                                   # close() checkpoints the job
        except Exception as e:
            await asyncio.to_thread(self._retry_or_fail, job_id, job, e)
        finally:
            self._running.pop(job_id, None)

    async def _execute(self, job, args):
        """Run the instruction as a scheduled turn, mirroring the legacy
        Scheduler.tick: background context set (review-safe tool policy),
        hard deadline, cancellable TurnIO."""
        from agent.orchestrator import TurnIO
        instruction = str(args.get("instruction") or "").strip()
        if not instruction:
            raise ValueError("scheduled job has no instruction")
        deadline = float(getattr(background, "MAX_SECONDS", 300))
        token = background.scheduled.set(background.Run(self, bool(args.get("speak"))))
        try:
            async with asyncio.timeout(deadline):
                answer = await self.bot.process_stream(
                    instruction, TurnIO(cancel=asyncio.Event()))
        finally:
            background.scheduled.reset(token)
        return answer or ""

    def _finish(self, job_id, reply):
        args = self.db.job_arguments(job_id)
        self.db.add_receipt(job_id, "scheduled.run", "ok",
                            evidence={"reply": reply[:4000],
                                      "occurrence_key": args.get("occurrence_key")})
        self.db.succeed(job_id, lease_owner=WORKER)

    async def _speak(self, reply):
        try:
            await self.speaker(reply)
        except Exception:
            logger.exception("P02 speak failed")

    def _retry_or_fail(self, job_id, job, error):
        """Bounded retries: 'failed' is terminal in the P01 state machine, so
        the final outcome is a validated transition, not a raw status write.
        'job' is the claim-time snapshot; claim already incremented attempt,
        so max_attempts=N means N executions in total."""
        attempt = int(job.get("attempt") or 0)
        try:
            if attempt < self.max_attempts:
                self.db.transition(job_id, "queued",
                                   reason=f"retry {attempt}/{self.max_attempts}: {error}")
                logger.warning("P02 job {} failed (attempt {}): requeued",
                               job_id, attempt)
            else:
                self.db.transition(job_id, "failed",
                                   reason=f"after {attempt} attempts: {error}")
                logger.error("P02 job {} failed after {} attempts", job_id, attempt)
        except JobError as je:
            logger.error("P02 job {} state changed under us ({}); not touching",
                         job_id, je)


# ---- durable tool surface ---------------------------------------------------


class DurableSchedulerSkill(BaseSkill):
    """Registry skill backed by durable schedules (drop-in replacement for
    agent.background.SchedulerTool): same tool names and arguments, but the
    state lives in the P02 schema and survives restarts. 'when' additionally
    accepts HH:MM (today, or tomorrow if past); everything else matches the
    legacy semantics exactly."""

    name = "scheduler"
    description = "Durable scheduled tasks on the job queue (survive restarts)"

    def __init__(self, control: "ControlPlane"):
        super().__init__()
        self.control = control

    def get_tools(self):
        # Identical tool names/args to the legacy background.Scheduler so
        # prompts, rules and audits carry over unchanged.
        return [tool("schedule_task", "instruction", instruction=S, when=S, every=S, speak="boolean"),
                tool("list_scheduled"), tool("cancel_scheduled", "id", id=S)]

    async def execute(self, tool_name, arguments):
        try:
            return ok(tool_name, tasks=await asyncio.to_thread(
                self._change, tool_name, arguments))
        except (OSError, ValueError, KeyError, JobError) as exc:
            return SkillResult(status=Status.ERROR, message=str(exc))

    def _change(self, name, args):
        db = self.control.db
        if name == "schedule_task":
            instruction = str(args.get("instruction") or "").strip()
            has_when, has_every = "when" in args, "every" in args
            if has_when == has_every or not instruction:
                raise ValueError(
                    "Provide an instruction and either ISO when (or HH:MM) or every (e.g. 10m)")
            if has_every:
                every_secs = background.interval(args["every"])
                due = time.time() + every_secs
            else:
                due, every_secs = parse_when(args["when"]), None
            sid = db.add_schedule(instruction=instruction, due_ts=due,
                                  every_secs=every_secs,
                                  speak=bool(args.get("speak", False)),
                                  source="chat")
            return f"Scheduled ({sid[:8]})."
        if name == "list_scheduled":
            rows = db.list_schedules()
            if not rows:
                return "No scheduled tasks."
            lines = []
            for r in rows:
                state = "on" if r["enabled"] else "off"
                extra = f", every {r['every_secs']:.0f}s" if r["every_secs"] else ""
                lines.append(f"[{r['id'][:8]}] due {r['due_utc']} ({state}{extra}) "
                             f"{r['instruction'][:60]}")
            return "\n".join(lines)
        if name == "cancel_scheduled":
            sid = str(args.get("id") or "").strip()
            match = next((r for r in db.list_schedules()
                          if r["id"].startswith(sid)), None)
            if not match:
                raise ValueError("Unknown scheduled task")
            db.remove_schedule(match["id"])
            return f"Cancelled {match['id'][:8]}."
        raise ValueError(f"Unknown scheduled tool: {name}")
