"""Owner-defined recurring local work. Model output is data, never executable."""

import asyncio
import json
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from core.config import settings
from loguru import logger
from rules.store import Store, atomic, writer
from agent import local_writer as manager


def folder():
    return Path(settings.DATA_DIR) / "autonomy"


def paused():
    try:
        (folder() / "paused").stat()
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return True


def ambient_enabled():
    return (folder() / "ambient").is_file() and not paused()


def flag(name, on):
    if name not in {"paused", "ambient"}:
        raise ValueError("Unknown control")
    with writer(folder()):
        path = folder() / name
        if on:
            atomic(path, str(time.time_ns()).encode())
            if name == "paused":
                rows = load()
                for r in rows.values():
                    if r["state"] == "running":
                        r.update(state="paused", error="Paused by owner")
                        r.pop("lease", None)
                if rows:
                    save(rows)
        else:
            path.unlink(missing_ok=True)
        record("owner", name + (" on" if on else " off"))


def record(key, event):
    with (folder() / "events.jsonl").open("a", encoding="utf-8") as log:
        log.write(json.dumps([int(time.time()), key, event]) + "\n")


def load():
    path = folder() / "goals.json"
    return json.loads(path.read_bytes()) if path.is_file() else {}


def save(rows):
    atomic(folder() / "goals.json", json.dumps(rows, ensure_ascii=False).encode())


def create(goal, interval, runs, query="", tasks=False):
    if (
        not goal.strip()
        or len(goal) > 1200
        or len(query) > 180
        or not 1 <= interval <= 720
        or not 1 <= runs <= 90
    ):
        raise ValueError(
            "Enter a goal, 1–720 hours and 1–90 runs. Query limit is 180 characters."
        )
    key = uuid.uuid4().hex
    with writer(folder()):
        rows = load()
        rows[key] = dict(
            goal=goal.strip(),
            interval=interval,
            runs=runs,
            query=query.strip(),
            tasks=tasks,
            state="active",
            due=0,
            failures=0,
            completed=0,
            history=[],
            feedback="",
            error="",
        )
        save(rows)
        record(key, "created")
    return key


def update(key, action, feedback=""):
    with writer(folder()):
        rows = load()
        row = rows[key]
        if row["state"] == "finished" and action != "feedback":
            raise ValueError("Goal has reached its run limit.")
        if action == "pause":
            row["state"] = "paused"
        elif (
            action == "resume"
            and row["state"] == "paused"
            and row["completed"] < row["runs"]
        ):
            row.update(state="active", due=0, failures=0, error="")
        elif action == "feedback":
            row["feedback"] = feedback.strip()[:800]
            if row["state"] == "running":
                row.update(state="active", due=0)
        else:
            raise ValueError("Goal has reached its run limit.")
        row.pop("lease", None)
        save(rows)
        record(key, action)


def reliability(row):
    # Only count attempts with a known outcome. Never turn this into a general autonomy claim.
    completed = row["completed"]
    total = completed + row.get("failed_runs", 0)
    return (
        f"{completed}/{total} successful report runs ({completed / total:.0%})"
        if total
        else "No completed runs yet"
    )


def phone(body):
    if body == {"action": "pause"}:
        flag("paused", True)
    elif body != {"action": "status"}:
        raise ValueError("Resume on desktop")
    rows = list(load().values())
    text = [
        "Paused on PC" if paused() else "Background work enabled",
        f"{len(rows)} goals",
    ]
    for row in rows[-8:]:
        text.append(
            f"{row['goal'][:65]} · {row['state']} · {row['completed']}/{row['runs']} · {reliability(row)}"
        )
    return "\n".join(text)


def claim():
    with writer(folder()):
        if paused():
            return
        rows = load()
        now = time.time()
        for key, r in sorted(rows.items(), key=lambda item: item[1]["due"]):
            if r["due"] > now or r["state"] not in {"active", "running"}:
                continue
            if r["state"] == "running":
                r.update(
                    state="paused", error="Interrupted run. Inspect before resuming."
                )
                r["failed_runs"] = r.get("failed_runs", 0) + 1
                r.pop("lease", None)
                save(rows)
                record(key, "interrupted")
                return
            r.update(state="running", lease=uuid.uuid4().hex, due=now + 900)
            save(rows)
            record(key, "started")
            return key, r


def allowed(skill, tool, arguments):
    if paused():
        raise PermissionError("Background work paused")
    rules = Store(settings.DATA_DIR, settings.BASE_DIR.name)
    rule = rules.check("pre", skill, tool, arguments)
    if rule and rule["action"] in {"block", "require_approval"}:
        rules.audit(tool, arguments, rule, "blocked")
        raise PermissionError("Owner rule requires review")


def research(query):
    from skills.web_search import WebSearchSkill

    args = {"query": query, "max_results": 6}
    allowed("web_search", "search_web", args)
    result = WebSearchSkill()._execute("search_web", args)
    sources = {}
    for hit in (result.data or {}).get("results", []):
        u = urlsplit(hit["url"])
        if u.scheme == "https" and u.hostname and not u.username:
            sources.setdefault(
                u.hostname.removeprefix("www."),
                dict(url=hit["url"][:500], snippet=hit["snippet"][:400]),
            )
    if len(sources) < 2:
        raise ValueError("Need sources from multiple hosts")
    return list(sources.values())[:4]


def prepare(row):
    facts = dict(
        goal=row["goal"],
        owner_feedback=row["feedback"],
        cycle=row["completed"] + 1,
        limit=row["runs"],
        prior=row["history"][-2:],
    )
    if row["tasks"]:
        from tasks.store import TaskStore

        allowed("tasks", "list_tasks", {})
        store = TaskStore(settings.DATA_DIR)
        if store.corrupt:
            raise ValueError("Task storage unavailable")
        facts["open_tasks"] = [
            dict(title=t["title"], status=t["status"])
            for t in store.select(unfinished=True)[:15]
        ]
    sources = research(row["query"]) if row["query"] else []
    facts["sources"] = sources
    for attempt in range(2):
        if paused():
            raise PermissionError()
        candidate = manager.generate(
            "Advance the owner's goal by one useful milestone. Return JSON strings plan, work, next_step and lesson. "
            "Provide the actual local draft or analysis in work. Adapt to feedback, unfinished tasks and measured outcomes. "
            "Use source numbers for research, flag conflicts and uncertainty. Never claim external execution or request credentials.",
            facts,
        )
        required = ("plan", "work", "next_step", "lesson")
        if not all(
            isinstance(candidate.get(k), str) and candidate[k].strip() for k in required
        ):
            facts["correction"] = "Supply all four nonempty string fields."
            continue
        output = {k: candidate[k][:3000] for k in required}
        if any(
            old["work"].strip().casefold() == output["work"].strip().casefold()
            for old in row["history"]
        ):
            facts["correction"] = "Previous work duplicated. Advance the plan."
            continue
        if paused():
            raise PermissionError()
        check = manager.generate(
            "Check draft against the goal and source snippets. Require useful new progress, no unsupported factual claims or external actions. Return JSON with boolean valid and string correction.",
            dict(context=facts, draft=output),
        )
        if check.get("valid") is True:
            return dict(
                **output, sources=[s["url"] for s in sources], time=int(time.time())
            )
        facts["correction"] = str(check.get("correction", "Revise"))[:400]
    raise ValueError("Quality review failed")


def tick():
    if paused() or not (folder() / "goals.json").is_file():
        return
    item = claim()
    if not item:
        return
    key, row = item
    result = None
    try:
        allowed("autonomy", "goal_cycle", {"id": key})
        result = prepare(row)
    except Exception as exc:
        error = type(exc).__name__
        blocked = isinstance(exc, PermissionError)
    with writer(folder()):
        rows = load()
        current = rows[key]
        if current.get("lease") != row["lease"]:
            return
        current.pop("lease")
        if paused():
            current.update(state="paused", error="Paused during the last run")
        elif result is None:
            current["failed_runs"] = current.get("failed_runs", 0) + 1
            current["failures"] += 1
            stop = blocked or current["failures"] >= 3
            current.update(
                state="paused" if stop else "active",
                error=error,
                due=time.time() + 300 * 2 ** min(current["failures"] - 1, 3),
            )
        else:
            current["history"].append(result)
            current["completed"] += 1
            current.update(
                state="finished"
                if current["completed"] >= current["runs"]
                else "active",
                due=time.time() + current["interval"] * 3600,
                failures=0,
                error="",
            )
        save(rows)
        record(key, current["state"] + " " + current["error"])
        if current["state"] == "paused":
            return "A goal needs review. Open Owner Control.cmd."
        if result:
            return "A new goal report is ready in Owner Control.cmd."


async def maintain(stop, bot):
    while not stop.is_set():
        try:
            if (
                not bot._turn_lock.locked()
                and time.monotonic() - getattr(bot, "last_interaction", 0) > 30
            ):
                notice = await asyncio.to_thread(tick)
                if notice:
                    from bridge.server import bridge

                    await bridge.broadcast({"type": "voice_notice", "message": notice})
        except Exception as exc:
            logger.warning("Goal check unavailable ({})", type(exc).__name__)
        try:
            await asyncio.wait_for(stop.wait(), timeout=60)
        except asyncio.TimeoutError:
            pass
