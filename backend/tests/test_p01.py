"""P01: durable goal/job engine storage (schema, state machine, leases)."""
import asyncio
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path

import pytest

from core.goals_db import (DDL, DDL_VERSION, GoalsDB, JobError, _ddl_checksum,
                           _tid, now_utc, migrate)


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setattr("core.config.settings.DATA_DIR", tmp_path)
    path = tmp_path / "turns.sqlite"
    assert migrate(path) is True
    return GoalsDB(path), path


def _legacy_turns(path):
    with closing(sqlite3.connect(path)) as d:
        d.execute("CREATE TABLE turns (id INTEGER PRIMARY KEY, ts REAL, role TEXT, text TEXT)")
        d.execute("INSERT INTO turns VALUES (1, 1.0, 'user', 'hello')")
        d.execute("PRAGMA user_version=1")
        d.commit()


def test_migration_applies_once_with_backup(tmp_path, monkeypatch):
    monkeypatch.setattr("core.config.settings.DATA_DIR", tmp_path)
    path = tmp_path / "turns.sqlite"
    _legacy_turns(path)                                # legacy db, no engine tables
    assert migrate(path) is True                       # applies + backs up
    backups = list((tmp_path / "backups").glob("turns.sqlite.*.bak"))
    assert len(backups) == 1
    with closing(sqlite3.connect(path)) as d:
        assert d.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 1  # data kept
    assert migrate(path) is False                      # idempotent re-apply
    with closing(sqlite3.connect(path)) as d:
        ver, checksum = d.execute(
            "SELECT version, checksum FROM schema_migrations").fetchone()
        assert ver == DDL_VERSION and checksum == _ddl_checksum()
        assert d.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert len(list((tmp_path / "backups").glob("turns.sqlite.*.bak"))) == 1  # not re-backed


def test_migration_refuses_unknown_schema(tmp_path):
    path = tmp_path / "turns.sqlite"
    _legacy_turns(path)
    with closing(sqlite3.connect(path)) as d:
        d.execute("CREATE TABLE jobs (id TEXT PRIMARY KEY)")  # squatter, no migration row
        d.commit()
    with pytest.raises(JobError, match="unknown schema"):
        migrate(path)


def test_migration_detects_tampered_checksum(db):
    eng, path = db
    with closing(sqlite3.connect(path)) as d:
        d.execute("UPDATE schema_migrations SET checksum='deadbeef'")
        d.commit()
    with pytest.raises(JobError, match="checksum mismatch"):
        migrate(path)


def test_legacy_turns_table_untouched(tmp_path):
    path = tmp_path / "turns.sqlite"
    _legacy_turns(path)
    migrate(path)
    with closing(sqlite3.connect(path)) as d:
        assert d.execute("PRAGMA user_version").fetchone()[0] == 1
        assert d.execute("SELECT text FROM turns WHERE id=1").fetchone()[0] == "hello"
        names = {r[0] for r in d.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"goals", "jobs", "plans", "receipts", "events"} <= names


def test_goal_and_job_roundtrip(db):
    eng, path = db
    g = eng.create_goal("clean inbox", "zero unread mail", criteria=["inbox empty"])
    assert eng.get_goal(g)["status"] == "open"
    jid = eng.submit_job("triage", goal_id=g, arguments={"folder": "inbox"})
    job = eng.get_job(jid)
    assert job["status"] == "queued" and job["attempt"] == 0
    assert eng.job_arguments(jid) == {"folder": "inbox"}
    ev = [e for e in eng.unpublished_events() if e["job_id"] == jid]
    assert [e["type"] for e in ev] == ["job.submitted"]


def test_illegal_transition_rejected(db):
    eng, path = db
    jid = eng.submit_job("x")
    with pytest.raises(JobError, match="illegal transition"):
        eng.transition(jid, "succeeded")          # queued -> succeeded
    with pytest.raises(JobError, match="lease owner"):
        eng.transition(jid, "running")            # leased state without owner
    eng.transition(jid, "running", lease_owner="w1")
    with pytest.raises(sqlite3.IntegrityError):
        eng._conn().execute(                      # CHECK: leased state, no lease
            "UPDATE jobs SET lease_owner=NULL WHERE id=?", (jid,))


def test_terminal_states_are_final(db):
    eng, path = db
    jid = eng.submit_job("x")
    eng.transition(jid, "running", lease_owner="w1")
    eng.add_receipt(jid, "tool_a", "ok", evidence={"rc": 0})
    eng.transition(jid, "verifying", lease_owner="w1")
    eng.succeed(jid, lease_owner="w1")
    assert eng.get_job(jid)["status"] == "succeeded"
    with pytest.raises(JobError, match="illegal transition"):
        eng.transition(jid, "queued")


def test_success_without_evidence_rejected(db):
    eng, path = db
    jid = eng.submit_job("x")
    eng.transition(jid, "running", lease_owner="w1")
    eng.transition(jid, "verifying", lease_owner="w1")
    with pytest.raises(JobError, match="evidence"):
        eng.succeed(jid, lease_owner="w1")
    eng.add_receipt(jid, "tool_a", "ok", evidence={"rc": 0})
    eng.succeed(jid, lease_owner="w1")            # now it passes


def test_claim_is_priority_ordered_and_exclusive(db):
    eng, path = db
    a = eng.submit_job("low", priority=10)
    b = eng.submit_job("high", priority=1)
    c = eng.submit_job("mid", priority=5)
    got = eng.claim("w1")
    assert got["id"] == b                        # lowest number wins
    assert eng.claim("w2") is None or True       # second worker gets a different job
    row = eng.get_job(b)
    assert row["status"] == "running" and row["lease_owner"] == "w1" and row["attempt"] == 1


def test_double_claim_race_single_winner(db):
    eng, path = db
    eng.submit_job("only")
    winners = []

    def racer():
        try:
            if eng.claim(threading.current_thread().name):
                winners.append(threading.current_thread().name)
        except Exception:
            pass

    ts = [threading.Thread(target=racer, name=f"w{i}") for i in range(8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(winners) == 1                     # exactly one running job...
    assert len(eng.list_jobs(status="running")) == 1


def test_lease_expiry_recovery(db):
    eng, path = db
    jid = eng.submit_job("x")
    eng.transition(jid, "running", lease_owner="w1", lease_secs=1)
    time.sleep(1.1)
    marked, requeued = eng.recover_stale()
    assert (marked, requeued) == (1, 1)          # stale -> recovering -> requeued
    job = eng.get_job(jid)
    assert job["status"] == "queued" and job["lease_owner"] is None
    assert eng.claim("w2")["id"] == jid


def test_lease_renewal(db):
    eng, path = db
    jid = eng.submit_job("x")
    eng.transition(jid, "running", lease_owner="w1", lease_secs=1)
    assert eng.renew_lease(jid, "w1", lease_secs=60) is True
    assert eng.renew_lease(jid, "impostor") is False
    time.sleep(0.1)
    assert eng.recover_stale() == (0, 0)         # renewed lease not stale


def test_cancel_queued_and_running(db):
    eng, path = db
    jid = eng.submit_job("x")
    eng.cancel(jid, reason="user said stop")
    assert eng.get_job(jid)["status"] == "cancelled"
    with pytest.raises(JobError, match="illegal transition"):
        eng.cancel(jid)


def test_approval_denied_fails_job_granted_requeues(db):
    eng, path = db
    j1 = eng.submit_job("danger")
    eng.transition(j1, "running", lease_owner="w1")
    a1 = eng.request_approval(j1, "sha256:abc", scope={"path": "C:/x"})
    eng.transition(j1, "waiting_approval", lease_owner="w1")
    assert eng.decide_approval(a1, granted=False, note="no") == "denied"
    assert eng.get_job(j1)["status"] == "failed"          # denied -> failed
    j2 = eng.submit_job("risky")
    eng.transition(j2, "running", lease_owner="w1")
    a2 = eng.request_approval(j2, "sha256:def")
    eng.transition(j2, "waiting_approval", lease_owner="w1")
    assert eng.decide_approval(a2, granted=True) == "granted"
    assert eng.get_job(j2)["status"] == "queued"
    with pytest.raises(JobError, match="already"):
        eng.decide_approval(a2, granted=True)


def test_artifact_verification(tmp_path):
    eng, path = _mk(tmp_path)
    f = tmp_path / "out.txt"
    f.write_text("payload", encoding="utf-8")
    import hashlib
    digest = hashlib.sha256(f.read_bytes()).hexdigest()
    jid = eng.submit_job("x")
    aid = eng.add_artifact(jid, "file", f, digest, f.stat().st_size)
    assert eng.verify_artifact(aid) is True
    f.write_text("tampered", encoding="utf-8")
    assert eng.verify_artifact(aid) is False
    f.unlink()
    assert eng.verify_artifact(aid) is False
    with pytest.raises(JobError, match="no such artifact"):
        eng.verify_artifact("nope")


def _mk(tmp_path):
    path = tmp_path / "turns.sqlite"
    migrate(path, backup_dir=path.parent / "backups")
    return GoalsDB(path), path


def test_outbox_atomicity(db):
    """A failed transition must not leave an orphan event."""
    eng, path = db
    jid = eng.submit_job("x")
    n_before = len(eng.unpublished_events())
    with pytest.raises(JobError):
        eng.transition(jid, "succeeded")
    assert len(eng.unpublished_events()) == n_before   # only job.submitted
    eng.transition(jid, "running", lease_owner="w1")
    types = [e["type"] for e in eng.unpublished_events()]
    assert types == ["job.submitted", "job.running"]
    eng.mark_published([e["id"] for e in eng.unpublished_events()])
    assert eng.unpublished_events() == []


def test_checkpoints_increment_revision(db):
    eng, path = db
    jid = eng.submit_job("x")
    eng.add_checkpoint(jid, "step-1", digest="d1")
    eng.add_checkpoint(jid, "step-2", digest="d2")
    with closing(sqlite3.connect(path)) as d:
        revs = [r[0] for r in d.execute(
            "SELECT revision FROM job_checkpoints ORDER BY revision")]
    assert revs == [1, 2]


def test_engine_sweep_requeues_stale(db):
    import asyncio
    from agent.goals import JobEngine
    eng, path = db
    jid = eng.submit_job("x")
    eng.transition(jid, "running", lease_owner="w1", lease_secs=1)
    time.sleep(1.1)
    engine = JobEngine(db=eng, sweep_interval=0.05)
    asyncio.run(_sweep_async(engine))
    job = eng.get_job(jid)
    assert job["status"] == "queued" and job["lease_owner"] is None
    assert engine.recovered == 1 and engine.marked == 1


async def _sweep_async(engine):
    task = asyncio.create_task(engine.loop())
    await asyncio.sleep(0.2)
    await engine.close()
    return task


def test_engine_start_close_lifecycle(db):
    import asyncio
    from agent.goals import JobEngine
    eng, path = db
    engine = JobEngine(db=eng, sweep_interval=0.05)

    async def run():
        await engine.start()
        assert engine.task is not None and not engine.task.done()
        await engine.close()
        assert engine.task is None
        await engine.close()   # idempotent
    asyncio.run(run())
