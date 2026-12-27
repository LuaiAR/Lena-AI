"""Opt-in timer queue, independent of the scheduling puzzle solver."""
import asyncio
import contextvars
import json
import math
import re
import threading
import time
from datetime import datetime
from uuid import uuid4

from loguru import logger
from core.config import settings
from resources.monitor import monitor
from rules.store import atomic, writer
from skills.base import BaseSkill, SkillResult, SkillResultStatus as Status
from skills.file_tools import tool, S, ok

scheduled = contextvars.ContextVar("scheduled", default=None)
reviewing = contextvars.ContextVar("scheduled_review", default=None)
MAX_CALLS = 10
MAX_SECONDS = 120


def interval(value):
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([smhd]?)", str(value).strip().lower())
    if not match:
        raise ValueError("Use seconds or a duration such as 30m, 2h or 1d")
    seconds = float(match[1]) * {"":1,"s":1,"m":60,"h":3600,"d":86400}[match[2]]
    if seconds < 1 or not math.isfinite(seconds):
        raise ValueError("Interval must be at least one second")
    return seconds


class PreflightUnavailable(Exception):
    """The scheduler may retry only before dispatch."""


class Run:
    def __init__(self, scheduler, speak):
        self.scheduler = scheduler
        self.speak = speak
        self.deadline = time.monotonic() + MAX_SECONDS
        self.calls = 0
        self.pending = set()

    def defer(self, registry, name, args):
        key = json.dumps([name, args], sort_keys=True)
        if key in self.pending:
            return
        self.pending.add(key)

        async def review():
            # Independent user action. Recheck rules and force a fresh one-time decision.
            reviewing.set(self.speak)
            from .missions import paused
            if await asyncio.to_thread(paused):
                return
            result = await registry.execute_tool(name, args)
            from core import turns_db
            turns_db.add_turn(self.scheduler.bot.session_id, f"Pending action: {name}",
                              result.message, [{"tool": name, "status": result.status.value}], {})

        task = asyncio.create_task(review(), context=contextvars.Context())
        self.scheduler.reviews.add(task)
        task.add_done_callback(self.scheduler.reviews.discard)


class Scheduler(BaseSkill):
    name = "scheduler"
    description = "Schedule, list or cancel local timers"

    def __init__(self, bot):
        super().__init__()
        self.bot = bot
        self.path = settings.DATA_DIR / "scheduled.json"
        self.lock = threading.Lock()
        self.reviews = set()
        self.speaker = None
        self.started = time.monotonic()
        self.task = None

    def get_tools(self):
        return [tool("schedule_task", "instruction", instruction=S, when=S, every=S, speak="boolean"),
                tool("list_scheduled"), tool("cancel_scheduled", "id", id=S)]

    def _change(self, name, args):
        with self.lock, writer(self.path.parent):
            rows = json.loads(self.path.read_bytes()) if self.path.exists() else []
            if not isinstance(rows, list):
                raise ValueError("Invalid scheduled.json")
            if name == "list_scheduled":
                return rows
            now = time.time()
            if name == "schedule_task":
                if ("when" in args) == ("every" in args) or not args["instruction"].strip():
                    raise ValueError("Provide an instruction and either ISO when or every (e.g. 10m)")
                repeat = interval(args["every"]) if "every" in args else None
                due = now + repeat if repeat else datetime.fromisoformat(args["when"]).timestamp()
                result = dict(id=uuid4().hex, instruction=args["instruction"], next=due,
                              every=repeat, speak=args.get("speak", False))
                rows.append(result)
            elif name == "cancel_scheduled":
                result = next((r for r in rows if r["id"] == args["id"]), None)
                if not result:
                    raise ValueError("Unknown scheduled task")
                rows.remove(result)
            else:
                result = min(rows, key=lambda r:r["next"], default=None)
                if not result or result["next"] > now:
                    return None
                if result["every"]:
                    result["next"] = now + result["every"]
                else:
                    rows.remove(result)
            atomic(self.path, json.dumps(rows, ensure_ascii=False, allow_nan=False).encode())
            return result

    async def execute(self, tool_name, arguments):
        try:
            return ok(tool_name, tasks=await asyncio.to_thread(self._change, tool_name, arguments))
        except (OSError, ValueError, KeyError) as exc:
            return SkillResult(status=Status.ERROR, message=str(exc))

    def idle(self):
        return (not monitor.busy() and not self.bot._turn_lock.locked()
                and time.monotonic() - getattr(self.bot, "last_interaction", self.started) > 15)

    async def tick(self):
        from .missions import paused
        if await asyncio.to_thread(paused):
            return
        from agent.orchestrator import TurnIO
        if not self.idle() or not await asyncio.to_thread(self.path.exists):
            return
        row = await asyncio.to_thread(self._change, "claim", {})
        if not row:
            return
        if not self.idle():
            await asyncio.to_thread(self._restore, row)
            return
        token = scheduled.set(Run(self, row["speak"]))
        try:
            answer = None
            async with asyncio.timeout(MAX_SECONDS):
                answer = await self.bot.process_stream(row["instruction"], TurnIO(cancel=asyncio.Event()))
                if row["speak"] and self.speaker:
                    await self.speaker(answer)
        except PreflightUnavailable:
            await asyncio.to_thread(self._retry_unstarted, row)
        except TimeoutError:
            if answer is None:
                from core import turns_db
                turns_db.add_turn(self.bot.session_id, row["instruction"], "Scheduled turn timed out.", [], {})
        finally:
            scheduled.reset(token)

    def _retry_unstarted(self, row):
        # A failed model check happened before execution. Never replay a started action.
        if row.get("every") or row.get("model_retries", 0) >= 3:
            return
        count = row.get("model_retries", 0) + 1
        with self.lock, writer(self.path.parent):
            rows = json.loads(self.path.read_bytes())
            if any(r["id"] == row["id"] for r in rows):
                return
            rows.append(dict(row, model_retries=count, next=time.time() + 30 * 2 ** (count - 1)))
            atomic(self.path, json.dumps(rows).encode())

    def _restore(self, row):
        with self.lock, writer(self.path.parent):
            rows = json.loads(self.path.read_bytes())
            if row["every"]:
                rows = [r for r in rows if r["id"] != row["id"]]
            rows.append(dict(row, next=time.time()))
            atomic(self.path, json.dumps(rows).encode())

    async def loop(self):
        while True:
            try:
                await self.tick()
            except Exception:
                logger.exception("Scheduled task unavailable")
                await asyncio.sleep(30)
            await asyncio.sleep(1)

    async def close(self):
        jobs = list(self.reviews) + ([self.task] if self.task else [])
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
