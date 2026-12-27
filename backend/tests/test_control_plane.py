"""P02: control plane - durable scheduler on the P01 job queue.

No llama-server, GPU, mic or network: the loop is driven against a FakeBot,
the durable state lives in a temp-dir sqlite migrated by the real P01 DDL.
"""
import asyncio
import json
import time
from datetime import datetime, timedelta

import pytest

from agent.background import Scheduler
from agent.control_plane import (ControlPlane, DurableSchedulerSkill,
                                 parse_when)
from core.goals_db import GoalsDB, migrate
from skills.base import SkillResultStatus as Status


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setattr("core.config.settings.DATA_DIR", tmp_path)
    path = tmp_path / "turns.sqlite"
    assert migrate(path) is True
    return GoalsDB(path)


class FakeBot:
    session_id = "test"

    def __init__(self, fail_times=0, reply="done", gate=None):
        self.calls = []
        self.fail_times = fail_times
        self.reply = reply
        self.gate = gate                      # asyncio.Event process_stream waits on

    async def process_stream(self, instruction, io):
        self.calls.append(instruction)
        if self.gate:
            await self.gate.wait()
        if len(self.calls) <= self.fail_times:
            raise RuntimeError("scheduled boom")
        return self.reply


async def until(pred, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        await asyncio.sleep(0.02)
    return False


def make(db, bot, **kw):
    kw.setdefault("loop_interval", 0.03)
    kw.setdefault("scheduler_json", str(db.path.parent / "nonexistent.json"))
    return ControlPlane(bot, db=db, **kw)


def one_job(db):
    jobs = db.list_jobs()
    assert len(jobs) == 1, f"expected exactly 1 job, got {len(jobs)}"
    return jobs[0]


def job_state(db, status):
    """Polling predicate: exactly one job exists and it has ``status``."""
    jobs = db.list_jobs()
    return len(jobs) == 1 and jobs[0]["status"] == status


# ---- when parsing (legacy-compatible + HH:MM addition) ---------------------

def test_parse_when_iso_passthrough():
    iso = "2030-01-02T03:04:05"
    assert parse_when(iso) == datetime.fromisoformat(iso).timestamp()


def test_parse_when_hhmm_rolls_to_tomorrow_when_past():
    now = datetime.now()
    past_dt = now - timedelta(minutes=30)
    if past_dt.date() != now.date():
        pytest.skip("midnight window: now-30min falls on the previous day, "
                    "clock-comparison can't detect it")
    ts = parse_when(past_dt.strftime("%H:%M"))
    assert datetime.fromtimestamp(ts).date() > now.date()


def test_parse_when_rejects_empty_and_garbage():
    for bad in ("", "   ", "next tuesday", "25:99"):
        with pytest.raises(ValueError):
            parse_when(bad)


# ---- happy path -------------------------------------------------------------

@pytest.mark.asyncio
async def test_scheduled_job_runs_end_to_end(db):
    sid = db.add_schedule("summarise inbox", time.time() - 1, source="test")
    bot = FakeBot(reply="all clear")
    cp = make(db, bot)
    await cp.start()
    try:
        assert await until(lambda: job_state(db, "succeeded")), \
            "job never reached succeeded"
    finally:
        await cp.close()
    assert bot.calls == ["summarise inbox"]
    job = one_job(db)
    assert job["status"] == "succeeded" and job["lease_owner"] is None
    receipts = db.receipts_for(job["id"])
    assert any(r["tool"] == "scheduled.run" and r["status"] == "ok"
               for r in receipts)
    occ = db.occurrences(state="dispatched")
    assert len(occ) == 1 and occ[0]["schedule_id"] == sid
    # one-shot schedule is disabled after firing
    sch = next(r for r in db.list_schedules() if r["id"] == sid)
    assert sch["enabled"] == 0


@pytest.mark.asyncio
async def test_idle_gate_delays_claim(db):
    db.add_schedule("quiet work", time.time() - 1, source="test")
    busy = {"v": True}
    bot = FakeBot()
    cp = make(db, bot, idle=lambda: not busy["v"])
    await cp.start()
    try:
        assert await until(lambda: db.list_jobs() != []), "job never queued"
        await asyncio.sleep(0.2)                      # several loop ticks
        assert bot.calls == [] and one_job(db)["status"] == "queued"
        busy["v"] = False                             # lane goes idle
        assert await until(lambda: job_state(db, "succeeded"))
    finally:
        await cp.close()
    assert bot.calls == ["quiet work"]


@pytest.mark.asyncio
async def test_speak_callback_receives_reply(db):
    db.add_schedule("read the news", time.time() - 1, speak=True, source="test")
    spoken = []

    async def speaker(text):
        spoken.append(text)

    bot = FakeBot(reply="hello there")
    cp = make(db, bot)
    cp.speaker = speaker
    await cp.start()
    try:
        assert await until(lambda: job_state(db, "succeeded"))
        assert await until(lambda: spoken != []), "speaker never called"
    finally:
        await cp.close()
    assert spoken == ["hello there"]


# ---- retry / failure ---------------------------------------------------------

@pytest.mark.asyncio
async def test_transient_failure_retries_then_succeeds(db):
    db.add_schedule("flaky", time.time() - 1, source="test")
    bot = FakeBot(fail_times=1)
    cp = make(db, bot, max_attempts=3)
    await cp.start()
    try:
        assert await until(lambda: job_state(db, "succeeded")), \
            "retry never recovered"
    finally:
        await cp.close()
    assert bot.calls == ["flaky", "flaky"]
    assert one_job(db)["attempt"] == 2


@pytest.mark.asyncio
async def test_retries_are_bounded_and_never_re_run(db):
    db.add_schedule("doomed", time.time() - 1, source="test")
    bot = FakeBot(fail_times=99)
    cp = make(db, bot, max_attempts=2)
    await cp.start()
    try:
        assert await until(lambda: job_state(db, "failed")), \
            "job never reached failed"
    finally:
        await cp.close()
    assert bot.calls == ["doomed", "doomed"]          # exactly max_attempts
    await asyncio.sleep(0.15)                         # further ticks change nothing
    assert bot.calls == ["doomed", "doomed"]


# ---- durability ---------------------------------------------------------------

def test_enqueue_due_deduplicates_and_advances_repeats(db):
    db.add_schedule("repeat me", time.time() - 1, every_secs=60, source="test")
    first = db.enqueue_due(time.time())
    assert len(first) == 1
    assert db.enqueue_due(time.time()) == []          # same due: already queued
    later = db.enqueue_due(time.time() + 61)          # due advanced by one period
    assert len(later) == 1 and later[0]["job_id"] != first[0]["job_id"]
    assert db.enqueue_due(time.time() + 61) == []


@pytest.mark.asyncio
async def test_inflight_job_survives_restart(db):
    db.add_schedule("long task", time.time() - 1, source="test")
    gate = asyncio.Event()
    cp1 = make(db, FakeBot(gate=gate))
    await cp1.start()
    await asyncio.sleep(0.1)                         # claim + park in process_stream
    assert one_job(db)["status"] == "running"
    await cp1.close()                                 # crash/shutdown mid-run
    assert one_job(db)["status"] == "queued"          # checkpointed, lease freed

    bot2 = FakeBot(reply="finished after restart")
    cp2 = make(db, bot2)
    await cp2.start()
    try:
        assert await until(lambda: job_state(db, "succeeded")), \
            "restarted plane never redelivered"
    finally:
        await cp2.close()
    assert bot2.calls == ["long task"]
    assert len(db.occurrences(state="dispatched")) == 1   # no duplicate side effect


# ---- legacy scheduled.json import ---------------------------------------------

@pytest.mark.asyncio
async def test_legacy_import_is_once_and_non_destructive(db, tmp_path):
    legacy = tmp_path / "scheduled.json"
    before = [
        {"id": "aaa", "instruction": "standup notes",
         "next": time.time() + 3600, "every": None, "speak": False},
        {"id": "bbb", "instruction": "water plants",
         "next": time.time() + 600, "every": 600, "speak": True},
        {"instruction": "malformed: no 'next'"},
    ]
    legacy.write_text(json.dumps(before), encoding="utf-8")
    raw = legacy.read_bytes()

    busy = {"v": True}                                # gate off: import only
    cp1 = make(db, FakeBot(), idle=lambda: not busy["v"], scheduler_json=str(legacy))
    await cp1.start()
    assert cp1.imported == 2                         # malformed entry skipped
    rows = db.list_schedules()
    assert {r["source"] for r in rows} == {"legacy"}
    assert {r["instruction"] for r in rows} == {"standup notes", "water plants"}
    assert legacy.read_bytes() == raw                # legacy file untouched

    cp2 = make(db, FakeBot(), idle=lambda: not busy["v"], scheduler_json=str(legacy))
    await cp2.start()
    assert cp2.imported == 0                         # second boot imports nothing
    assert len(db.list_schedules()) == 2
    await cp1.close()
    await cp2.close()


# ---- tool surface parity with the legacy scheduler skill -----------------------

def test_tool_surface_matches_legacy_scheduler(tmp_path, monkeypatch):
    monkeypatch.setattr("core.config.settings.DATA_DIR", tmp_path)
    legacy = Scheduler(object())                     # __init__ touches nothing on disk
    durable = DurableSchedulerSkill(control=object())
    assert durable.name == legacy.name
    assert durable.get_tools() == legacy.get_tools()


@pytest.mark.asyncio
async def test_skill_roundtrip_schedule_list_cancel(db):
    cp = make(db, FakeBot())
    skill = DurableSchedulerSkill(cp)

    res = await skill.execute("schedule_task",
                              {"instruction": "check inbox", "when": "07:30"})
    assert res.status == Status.SUCCESS and "Scheduled" in res.data["tasks"]
    res = await skill.execute("schedule_task",
                              {"instruction": "stretch", "every": "10m"})
    assert res.status == Status.SUCCESS
    res = await skill.execute("list_scheduled", {})
    assert "check inbox" in res.data["tasks"] and "stretch" in res.data["tasks"]

    res = await skill.execute("schedule_task", {"instruction": "x", "when": "07:30",
                                                "every": "5m"})
    assert res.status == Status.ERROR and "either" in res.message
    res = await skill.execute("schedule_task", {"instruction": "x"})
    assert res.status == Status.ERROR

    sid = db.list_schedules()[0]["id"]
    res = await skill.execute("cancel_scheduled", {"id": sid[:8]})
    assert res.status == Status.SUCCESS
    assert len(db.list_schedules()) == 1
    res = await skill.execute("cancel_scheduled", {"id": "deadbeef"})
    assert res.status == Status.ERROR and "Unknown" in res.message
    await cp.close()


@pytest.mark.asyncio
async def test_list_when_empty(db):
    skill = DurableSchedulerSkill(make(db, FakeBot()))
    res = await skill.execute("list_scheduled", {})
    assert res.status == Status.SUCCESS and "No scheduled tasks" in res.data["tasks"]
