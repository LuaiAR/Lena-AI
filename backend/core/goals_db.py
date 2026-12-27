"""P01 durable goal/job engine storage (approved schema, 2026-12-19).

Adds the goals/jobs/plans/receipts/events engine tables to data/turns.sqlite
next to the legacy `turns` table, which stays untouched. Migration is explicit
and versioned: a full file backup is taken before the first apply, the DDL and
the schema_migrations row land in one transaction, and re-applying is a no-op.

Deviation from the proposal (documented in docs/codex/notes.md): PRAGMA
user_version of turns.sqlite is NOT bumped, because TurnsDB rejects any value
outside (0, 1); schema_migrations is the single guard for these tables.

Job arguments live in the `job.submitted` outbox event payload (the approved
jobs table has no arguments column). Secrets policy: callers store secret
REFERENCES only, never values.
"""
import hashlib
import json
import shutil
import sqlite3
import threading
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from core.config import settings
from loguru import logger

# Approved DDL (trash/2026-12-19/P01_0001_proposed_init.sql, sha256 of file
# e4d2d1321680ba4abd9a1ae80060b81d82cf1a785bafddd2d2a798cee003499f).
DDL_VERSION = 1
DDL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
  version     INTEGER PRIMARY KEY,
  applied_utc TEXT NOT NULL,
  checksum    TEXT NOT NULL
);
CREATE TABLE goals (
  id           TEXT PRIMARY KEY,
  created_utc  TEXT NOT NULL,
  updated_utc  TEXT NOT NULL,
  title        TEXT NOT NULL,
  objective    TEXT NOT NULL,
  status       TEXT NOT NULL DEFAULT 'open'
               CHECK (status IN ('open','achieved','abandoned')),
  origin       TEXT NOT NULL DEFAULT 'user',
  criteria     TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE jobs (
  id                 TEXT PRIMARY KEY,
  goal_id            TEXT REFERENCES goals(id) ON DELETE SET NULL,
  parent_job_id      TEXT REFERENCES jobs(id)  ON DELETE SET NULL,
  kind               TEXT NOT NULL,
  status             TEXT NOT NULL DEFAULT 'queued'
                     CHECK (status IN ('queued','planning','running','verifying',
                                       'succeeded','waiting_approval','paused',
                                       'recovering','failed','cancelled')),
  priority           INTEGER NOT NULL DEFAULT 0,
  attempt            INTEGER NOT NULL DEFAULT 0,
  lease_owner        TEXT,
  lease_expires_utc  TEXT,
  created_utc        TEXT NOT NULL,
  updated_utc        TEXT NOT NULL,
  CHECK ((status IN ('running','verifying','recovering')) = (lease_owner IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS idx_jobs_claim ON jobs(status, priority, lease_expires_utc);
CREATE TABLE plans (
  id          TEXT PRIMARY KEY,
  job_id      TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  version     INTEGER NOT NULL,
  status      TEXT NOT NULL DEFAULT 'draft'
              CHECK (status IN ('draft','proposed','approved','superseded','rejected')),
  content     TEXT NOT NULL,
  created_utc TEXT NOT NULL,
  UNIQUE (job_id, version)
);
CREATE TABLE plan_steps (
  id           TEXT PRIMARY KEY,
  plan_id      TEXT NOT NULL REFERENCES plans(id) ON DELETE CASCADE,
  ordinal      INTEGER NOT NULL,
  kind         TEXT NOT NULL CHECK (kind IN ('tool','verify','wait','human')),
  tool_name    TEXT,
  arguments    TEXT NOT NULL DEFAULT '{}',
  depends_on   TEXT NOT NULL DEFAULT '[]',
  acceptance   TEXT NOT NULL DEFAULT '{}',
  status       TEXT NOT NULL DEFAULT 'pending'
               CHECK (status IN ('pending','ready','running','done','failed','skipped')),
  UNIQUE (plan_id, ordinal)
);
CREATE TABLE receipts (
  id           TEXT PRIMARY KEY,
  job_id       TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  step_id      TEXT REFERENCES plan_steps(id) ON DELETE SET NULL,
  tool         TEXT NOT NULL,
  status       TEXT NOT NULL CHECK (status IN ('ok','error','denied','timeout')),
  started_utc  TEXT NOT NULL,
  finished_utc TEXT,
  evidence     TEXT NOT NULL DEFAULT '{}',
  error_class  TEXT
);
CREATE INDEX IF NOT EXISTS idx_receipts_job ON receipts(job_id);
CREATE TABLE artifacts (
  id           TEXT PRIMARY KEY,
  job_id       TEXT REFERENCES jobs(id) ON DELETE SET NULL,
  kind         TEXT NOT NULL,
  path         TEXT NOT NULL,
  sha256       TEXT NOT NULL,
  size_bytes   INTEGER NOT NULL,
  created_utc  TEXT NOT NULL,
  verified     INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_artifacts_job ON artifacts(job_id);
CREATE TABLE approvals (
  id            TEXT PRIMARY KEY,
  job_id        TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  step_id       TEXT REFERENCES plan_steps(id) ON DELETE SET NULL,
  action_digest TEXT NOT NULL,
  scope         TEXT NOT NULL DEFAULT '{}',
  state         TEXT NOT NULL DEFAULT 'pending'
                CHECK (state IN ('pending','granted','denied','expired')),
  created_utc   TEXT NOT NULL,
  expires_utc   TEXT,
  decided_utc   TEXT
);
CREATE TABLE events (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id        TEXT REFERENCES jobs(id) ON DELETE CASCADE,
  type          TEXT NOT NULL,
  payload       TEXT NOT NULL DEFAULT '{}',
  created_utc   TEXT NOT NULL,
  published_utc TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_unpublished ON events(published_utc, id);
CREATE TABLE job_checkpoints (
  id           TEXT PRIMARY KEY,
  job_id       TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  revision     INTEGER NOT NULL,
  state        TEXT NOT NULL,
  digest       TEXT NOT NULL,
  created_utc  TEXT NOT NULL,
  UNIQUE (job_id, revision)
);
"""

# P02 control-plane schema. Additive migration v2: the approved P01 DDL above
# is frozen (its checksum is recorded in docs/codex/notes.md as P00/P01 evidence),
# so new tables land in a separate versioned migration.
CP_VERSION = 2
CP_DDL = """
CREATE TABLE IF NOT EXISTS schedules (
  id TEXT PRIMARY KEY,
  created_utc TEXT NOT NULL,
  updated_utc TEXT NOT NULL,
  instruction TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('once','repeat')),
  due_utc TEXT NOT NULL,
  every_secs REAL,
  speak INTEGER NOT NULL DEFAULT 0 CHECK (speak IN (0,1)),
  enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0,1)),
  source TEXT NOT NULL DEFAULT 'scheduler'
);
CREATE INDEX IF NOT EXISTS idx_schedules_due ON schedules(enabled, due_utc);
CREATE TABLE IF NOT EXISTS occurrences (
  id TEXT PRIMARY KEY,
  schedule_id TEXT NOT NULL REFERENCES schedules(id) ON DELETE CASCADE,
  occurrence_key TEXT NOT NULL UNIQUE,
  due_utc TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'queued' CHECK (state IN ('queued','dispatched','skipped')),
  job_id TEXT,
  created_utc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_occurrences_state ON occurrences(state, due_utc);
"""


LEASED = ("running", "verifying", "recovering")
TERMINAL = ("succeeded", "failed", "cancelled")
TRANSITIONS = {
    "queued": {"planning", "running", "cancelled"},
    "planning": {"running", "failed", "cancelled"},
    "running": {"verifying", "waiting_approval", "paused", "failed", "cancelled", "queued"},
    "verifying": {"succeeded", "running", "failed", "cancelled"},
    "waiting_approval": {"queued", "running", "paused", "cancelled", "failed"},
    "paused": {"queued", "cancelled"},
    "recovering": {"queued", "failed", "cancelled"},
    "succeeded": set(),
    "failed": set(),
    "cancelled": set(),
}


class JobError(Exception):
    """Engine-level rejection (bad transition, missing evidence, bad state)."""


def now_utc():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _tid():
    return uuid.uuid4().hex


def _iso_utc(epoch):
    """POSIX epoch -> the UTC 'YYYY-MM-DDTHH:MM:SS.ffffffZ' the schema stores."""
    return datetime.fromtimestamp(float(epoch), timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _ddl_checksum():
    stmts = [s.strip() for s in DDL.split(";") if s.strip()]
    return hashlib.sha256(";\n".join(stmts).encode("utf-8")).hexdigest()


def _cp_checksum():
    stmts = [s.strip() for s in CP_DDL.split(";") if s.strip()]
    return hashlib.sha256(";\n".join(stmts).encode("utf-8")).hexdigest()


def _migrations():
    """Ordered (version, ddl, checksum-fn) list. v1 is the approved P01 schema
    (frozen); v2 adds the P02 control-plane tables."""
    return ((DDL_VERSION, DDL, _ddl_checksum), (CP_VERSION, CP_DDL, _cp_checksum))


def migrate(db_path, backup_dir=None):
    """Apply pending engine migrations in order. Returns True if anything was
    applied, False if already current. Backs the file up once before applying;
    refuses unknown schemas and checksum tampering at any version."""
    db_path = Path(db_path)
    pending = None
    if db_path.exists() and db_path.stat().st_size > 0:
        with closing(sqlite3.connect(db_path)) as db:
            names = {r[0] for r in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            if "schema_migrations" in names:
                applied = {r[0]: r[1] for r in db.execute(
                    "SELECT version, checksum FROM schema_migrations")}
                pending = []
                for ver, _ddl, chk in _migrations():
                    if ver not in applied:
                        pending.append(ver)
                    elif applied[ver] != chk():
                        raise JobError(
                            f"migration v{ver} checksum mismatch; "
                            "schema was modified outside the migration runner")
            elif "goals" in names or "jobs" in names or "schedules" in names:
                raise JobError(
                    "refusing to migrate: engine tables exist without a "
                    "schema_migrations record (unknown schema)")
        if pending == []:
            return False
        backup_dir = Path(backup_dir) if backup_dir else settings.DATA_DIR / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup = backup_dir / f"turns.sqlite.{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.bak"
        shutil.copy2(db_path, backup)
        logger.info("Pre-migration backup of turns.sqlite -> {}", backup)
    if pending is None:                       # fresh or empty file: apply all
        pending = [v for v, _d, _c in _migrations()]
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(db_path, timeout=30)
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN")
        for ver, ddl, chk in _migrations():
            if ver not in pending:
                continue
            for stmt in [s for s in ddl.split(";") if s.strip()]:
                db.execute(stmt)
            db.execute(
                "INSERT INTO schema_migrations(version, applied_utc, checksum) "
                "VALUES(?,?,?)", (ver, now_utc(), chk()))
        db.execute("COMMIT")
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise JobError("post-migration integrity_check failed")
    except Exception:
        try:
            db.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    finally:
        db.close()
    logger.info("engine schema versions {} applied to {}", pending, db_path)
    return True


class GoalsDB:
    """Thread-safe engine storage. Short-lived connections per call (the
    commitments pattern) so temp-dir teardown never trips Windows locks."""

    def __init__(self, path=None):
        self.path = Path(path) if path else settings.DATA_DIR / "turns.sqlite"
        self.lock = threading.Lock()

    def _conn(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def _row(self, db, sql, args=()):
        row = db.execute(sql, args).fetchone()
        return dict(row) if row else None

    # ---- goals ----------------------------------------------------------
    def create_goal(self, title, objective, criteria=(), origin="user"):
        gid, ts = _tid(), now_utc()
        with self.lock, closing(self._conn()) as db, db:
            db.execute(
                "INSERT INTO goals(id,created_utc,updated_utc,title,objective,origin,criteria) "
                "VALUES(?,?,?,?,?,?,?)",
                (gid, ts, ts, title, objective, origin, json.dumps(list(criteria))))
        return gid

    def get_goal(self, goal_id):
        with closing(self._conn()) as db:
            return self._row(db, "SELECT * FROM goals WHERE id=?", (goal_id,))

    # ---- jobs -----------------------------------------------------------
    def submit_job(self, kind, goal_id=None, parent_job_id=None, priority=0,
                   arguments=None):
        jid, ts = _tid(), now_utc()
        with self.lock, closing(self._conn()) as db, db:
            db.execute(
                "INSERT INTO jobs(id,goal_id,parent_job_id,kind,status,priority,"
                "created_utc,updated_utc) VALUES(?,?,?,?, 'queued', ?,?,?)",
                (jid, goal_id, parent_job_id, kind, priority, ts, ts))
            self._emit(db, jid, "job.submitted",
                       {"kind": kind, "arguments": arguments or {}})
        return jid

    def get_job(self, job_id):
        with closing(self._conn()) as db:
            return self._row(db, "SELECT * FROM jobs WHERE id=?", (job_id,))

    def job_arguments(self, job_id):
        """Arguments captured at submit time (jobs table has no payload column
        in the approved schema; they live in the job.submitted outbox event)."""
        with closing(self._conn()) as db:
            row = self._row(db,
                "SELECT payload FROM events WHERE job_id=? AND type='job.submitted' "
                "ORDER BY id LIMIT 1", (job_id,))
        if not row:
            return {}
        try:
            return json.loads(row["payload"]).get("arguments", {})
        except (ValueError, TypeError):
            return {}

    def list_jobs(self, status=None, limit=100):
        with closing(self._conn()) as db:
            if status:
                rows = db.execute(
                    "SELECT * FROM jobs WHERE status=? ORDER BY priority, created_utc LIMIT ?",
                    (status, limit)).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM jobs ORDER BY updated_utc DESC LIMIT ?",
                    (limit,)).fetchall()
            return [dict(r) for r in rows]

    def _emit(self, db, job_id, type_, payload):
        db.execute(
            "INSERT INTO events(job_id,type,payload,created_utc) VALUES(?,?,?,?)",
            (job_id, type_, json.dumps(payload, default=str), now_utc()))

    def transition(self, job_id, to, *, lease_owner=None, lease_secs=None,
                   reason=None):
        """Validated state change; the outbox event lands in the same txn."""
        ts = now_utc()
        with self.lock, closing(self._conn()) as db, db:
            job = self._row(db, "SELECT * FROM jobs WHERE id=?", (job_id,))
            if not job:
                raise JobError(f"no such job: {job_id}")
            frm = job["status"]
            if to not in TRANSITIONS[frm]:
                raise JobError(f"illegal transition {frm} -> {to} for job {job_id}")
            if to in LEASED and not lease_owner:
                raise JobError(f"{to} requires a lease owner")
            if to in LEASED:
                from datetime import timedelta
                exp = (datetime.now(timezone.utc) + timedelta(seconds=lease_secs or 120)
                       ).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            else:
                exp = None
            # Leaving a leased state must clear the lease (schema CHECK ties
            # lease_owner to running/verifying/recovering); the prior owner
            # stays recorded in the job.* event payload for audit.
            owner = lease_owner if to in LEASED else None
            db.execute(
                "UPDATE jobs SET status=?, lease_owner=?, lease_expires_utc=?, "
                "updated_utc=?, attempt=attempt+? WHERE id=?",
                (to, owner, exp, ts, 1 if (frm, to) == ("queued", "running") else 0,
                 job_id))
            self._emit(db, job_id, f"job.{to}",
                       {"from": frm, "reason": reason, "lease_owner": lease_owner})
        return self.get_job(job_id)

    def claim(self, worker, lease_secs=120, kinds=None):
        """Atomic single-statement claim: highest-priority queued job. Returns
        the claimed row or None. Safe under concurrent workers."""
        now = now_utc()
        from datetime import timedelta
        exp = (datetime.now(timezone.utc) + timedelta(seconds=lease_secs)
               ).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        with self.lock, closing(self._conn()) as db, db:
            sql = (
                "UPDATE jobs SET status='running', lease_owner=?, lease_expires_utc=?, "
                "attempt=attempt+1, updated_utc=? "
                "WHERE id IN (SELECT id FROM jobs WHERE status='queued' "
                "  AND (lease_owner IS NULL OR lease_expires_utc < ?) ")
            args = [worker, exp, now, now]
            if kinds:
                sql += "  AND kind IN (%s) " % ",".join("?" * len(kinds))
                args.extend(kinds)
            sql += "  ORDER BY priority ASC, created_utc ASC LIMIT 1)"
            db.execute(sql, args)
            return self._row(
                db, "SELECT * FROM jobs WHERE lease_owner=? AND lease_expires_utc=? "
                    "AND status='running'", (worker, exp))

    def renew_lease(self, job_id, worker, lease_secs=120):
        from datetime import timedelta
        exp = (datetime.now(timezone.utc) + timedelta(seconds=lease_secs)
               ).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        with self.lock, closing(self._conn()) as db, db:
            cur = db.execute(
                "UPDATE jobs SET lease_expires_utc=?, updated_utc=? "
                "WHERE id=? AND lease_owner=? AND status IN ('running','verifying','recovering')",
                (exp, now_utc(), job_id, worker))
            return cur.rowcount == 1

    def cancel(self, job_id, reason=None):
        with closing(self._conn()) as db:
            job = self._row(db, "SELECT status FROM jobs WHERE id=?", (job_id,))
        if not job:
            raise JobError(f"no such job: {job_id}")
        return self.transition(job_id, "cancelled", reason=reason)

    def recover_stale(self):
        """Two-phase lease recovery. Stale running/verifying jobs become
        'recovering' (lease kept for forensics); recovering jobs whose lease
        has since expired are re-queued with no lease. Returns (marked, requeued)."""
        now = now_utc()
        with self.lock, closing(self._conn()) as db, db:
            a = db.execute(
                "UPDATE jobs SET status='recovering', updated_utc=? "
                "WHERE status IN ('running','verifying') AND lease_expires_utc < ?",
                (now, now)).rowcount
            b = db.execute(
                "UPDATE jobs SET status='queued', lease_owner=NULL, "
                "lease_expires_utc=NULL, updated_utc=? "
                "WHERE status='recovering' AND lease_expires_utc < ?",
                (now, now)).rowcount
        return a, b

    # ---- receipts / checkpoints / artifacts ------------------------------
    def add_receipt(self, job_id, tool, status, started=None, finished=None,
                    step_id=None, evidence=None, error_class=None):
        rid = _tid()
        with self.lock, closing(self._conn()) as db, db:
            db.execute(
                "INSERT INTO receipts(id,job_id,step_id,tool,status,started_utc,"
                "finished_utc,evidence,error_class) VALUES(?,?,?,?,?,?,?,?,?)",
                (rid, job_id, step_id, tool, status, started or now_utc(), finished,
                 json.dumps(evidence or {}, default=str), error_class))
        return rid

    def receipts_for(self, job_id):
        with closing(self._conn()) as db:
            return [dict(r) for r in db.execute(
                "SELECT * FROM receipts WHERE job_id=? ORDER BY started_utc", (job_id,))]

    def add_checkpoint(self, job_id, state, digest=""):
        cid = _tid()
        with self.lock, closing(self._conn()) as db, db:
            rev = db.execute(
                "SELECT COALESCE(MAX(revision),0)+1 FROM job_checkpoints WHERE job_id=?",
                (job_id,)).fetchone()[0]
            db.execute(
                "INSERT INTO job_checkpoints(id,job_id,revision,state,digest,created_utc) "
                "VALUES(?,?,?,?,?,?)", (cid, job_id, rev, state, digest, now_utc()))
        return cid

    def add_artifact(self, job_id, kind, path, sha256, size_bytes, verified=False):
        aid = _tid()
        with self.lock, closing(self._conn()) as db, db:
            db.execute(
                "INSERT INTO artifacts(id,job_id,kind,path,sha256,size_bytes,verified,created_utc) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (aid, job_id, kind, str(path), sha256, size_bytes, int(verified), now_utc()))
        return aid

    def verify_artifact(self, artifact_id):
        """Re-hash the file; set verified only when digest and size match."""
        with closing(self._conn()) as db:
            art = self._row(db, "SELECT * FROM artifacts WHERE id=?", (artifact_id,))
        if not art:
            raise JobError(f"no such artifact: {artifact_id}")
        p = Path(art["path"])
        ok = False
        if p.is_file():
            h = hashlib.sha256()
            size = 0
            with p.open("rb") as fh:
                for chunk in iter(lambda: fh.read(65536), b""):
                    h.update(chunk)
                    size += len(chunk)
            ok = h.hexdigest() == art["sha256"] and size == art["size_bytes"]
        with self.lock, closing(self._conn()) as db, db:
            db.execute("UPDATE artifacts SET verified=? WHERE id=?", (int(ok), artifact_id))
        return ok

    def succeed(self, job_id, lease_owner=None, require_evidence=True):
        """verifying -> succeeded. Refuses when the job has no ok receipt
        unless the caller explicitly waives evidence (require_evidence=False)."""
        with closing(self._conn()) as db:
            job = self._row(db, "SELECT * FROM jobs WHERE id=?", (job_id,))
        if not job:
            raise JobError(f"no such job: {job_id}")
        if job["status"] == "running" and lease_owner:
            self.transition(job_id, "verifying", lease_owner=lease_owner)
        if job["status"] not in ("running", "verifying"):
            raise JobError(f"cannot succeed job {job_id} from status {job['status']}")
        if require_evidence:
            with closing(self._conn()) as db:
                n = db.execute(
                    "SELECT COUNT(*) FROM receipts WHERE job_id=? AND status='ok'",
                    (job_id,)).fetchone()[0]
            if not n:
                raise JobError(
                    f"refusing to mark job {job_id} succeeded without evidence "
                    "(no ok receipt)")
        return self.transition(job_id, "succeeded", lease_owner=lease_owner)

    # ---- plans -----------------------------------------------------------
    def add_plan(self, job_id, content, steps=(), status="draft"):
        pid = _tid()
        with self.lock, closing(self._conn()) as db, db:
            ver = db.execute(
                "SELECT COALESCE(MAX(version),0)+1 FROM plans WHERE job_id=?",
                (job_id,)).fetchone()[0]
            db.execute(
                "INSERT INTO plans(id,job_id,version,status,content,created_utc) "
                "VALUES(?,?,?,?,?,?)", (pid, job_id, ver, status, content, now_utc()))
            for i, step in enumerate(steps):
                db.execute(
                    "INSERT INTO plan_steps(id,plan_id,ordinal,kind,tool_name,arguments,"
                    "depends_on,acceptance) VALUES(?,?,?,?,?,?,?,?)",
                    (_tid(), pid, i, step.get("kind", "tool"), step.get("tool_name"),
                     json.dumps(step.get("arguments", {}), default=str),
                     json.dumps(step.get("depends_on", [])),
                     json.dumps(step.get("acceptance", {}), default=str)))
        return pid

    def plan_for(self, job_id):
        with closing(self._conn()) as db:
            plan = self._row(
                db, "SELECT * FROM plans WHERE job_id=? ORDER BY version DESC LIMIT 1",
                (job_id,))
            if not plan:
                return None
            plan["steps"] = [dict(r) for r in db.execute(
                "SELECT * FROM plan_steps WHERE plan_id=? ORDER BY ordinal",
                (plan["id"],))]
            return plan

    def set_step_status(self, plan_step_id, status):
        with self.lock, closing(self._conn()) as db, db:
            db.execute("UPDATE plan_steps SET status=? WHERE id=?", (status, plan_step_id))

    # ---- approvals ---------------------------------------------------------
    def request_approval(self, job_id, action_digest, scope=None, step_id=None, ttl_secs=None):
        aid = _tid()
        with self.lock, closing(self._conn()) as db, db:
            expires = None
            if ttl_secs:
                from datetime import timedelta
                expires = (datetime.now(timezone.utc) + timedelta(seconds=ttl_secs)
                           ).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            db.execute(
                "INSERT INTO approvals(id,job_id,step_id,action_digest,scope,created_utc,"
                "expires_utc) VALUES(?,?,?,?,?,?,?)",
                (aid, job_id, step_id, action_digest,
                 json.dumps(scope or {}, default=str), now_utc(), expires))
            self._emit(db, job_id, "approval.requested",
                       {"approval_id": aid, "action_digest": action_digest})
        return aid

    def decide_approval(self, approval_id, granted, by="user", note=None):
        """Granted re-queues the job; denied fails it (user decision, user
        instruction 2026-12-19). Both in one txn."""
        state = "granted" if granted else "denied"
        with self.lock, closing(self._conn()) as db, db:
            ap = self._row(db, "SELECT * FROM approvals WHERE id=?", (approval_id,))
            if not ap:
                raise JobError(f"no such approval: {approval_id}")
            if ap["state"] != "pending":
                raise JobError(f"approval {approval_id} already {ap['state']}")
            db.execute(
                "UPDATE approvals SET state=?, decided_utc=? WHERE id=?",
                (state, now_utc(), approval_id))
            job = self._row(db, "SELECT * FROM jobs WHERE id=?", (ap["job_id"],))
            if not job:
                raise JobError(f"approval {approval_id} references missing job")
            to = "queued" if granted else "failed"
            if to not in TRANSITIONS[job["status"]]:
                raise JobError(
                    f"cannot {to} job {job['id']} from {job['status']} on approval")
            expires = None
            db.execute(
                "UPDATE jobs SET status=?, lease_owner=NULL, lease_expires_utc=NULL, "
                "updated_utc=? WHERE id=?", (to, now_utc(), ap["job_id"]))
            self._emit(db, ap["job_id"], f"job.{to}",
                       {"from": job["status"], "reason": f"approval {state} by {by}",
                        "note": note})
        return state

    # ---- outbox -------------------------------------------------------------
    def unpublished_events(self, limit=200):
        with closing(self._conn()) as db:
            return [dict(r) for r in db.execute(
                "SELECT * FROM events WHERE published_utc IS NULL ORDER BY id LIMIT ?",
                (limit,))]

    def mark_published(self, event_ids):
        with self.lock, closing(self._conn()) as db, db:
            db.executemany(
                "UPDATE events SET published_utc=? WHERE id=?",
                [(now_utc(), i) for i in event_ids])

    # ---- P02 control plane: schedules & deduplicated occurrences ----------

    def add_schedule(self, instruction, due_ts, every_secs=None, speak=False,
                     source="scheduler", source_id=None):
        """Register a durable schedule. due_ts is a POSIX epoch (float): the
        caller resolves scheduling semantics (local naive `when`, `every`
        intervals) so existing scheduled.json behaviour is preserved. Re-using
        a source_id is ignored (first registration wins), which makes import
        from legacy scheduled.json idempotent. Returns the schedule id, or None
    when the source_id was already registered (nothing inserted)."""
        if every_secs is not None and every_secs <= 0:
            raise JobError("every_secs must be positive")
        sid = source_id or _tid()
        ts = now_utc()
        kind = "repeat" if every_secs else "once"
        with self.lock, closing(self._conn()) as db, db:
            cur = db.execute(
                "INSERT OR IGNORE INTO schedules(id,created_utc,updated_utc,instruction,"
                "kind,due_utc,every_secs,speak,enabled,source) "
                "VALUES(?,?,?,?,?,?,?,?,1,?)",
                (sid, ts, ts, instruction, kind, _iso_utc(due_ts),
                 every_secs, 1 if speak else 0, source))
            return sid if cur.rowcount else None

    def list_schedules(self):
        with closing(self._conn()) as db:
            return [dict(r) for r in db.execute(
                "SELECT * FROM schedules ORDER BY due_utc")]

    def set_schedule_enabled(self, schedule_id, enabled):
        with self.lock, closing(self._conn()) as db, db:
            cur = db.execute(
                "UPDATE schedules SET enabled=?, updated_utc=? WHERE id=?",
                (1 if enabled else 0, now_utc(), schedule_id))
            if cur.rowcount == 0:
                raise JobError(f"no such schedule: {schedule_id}")

    def remove_schedule(self, schedule_id):
        """Deletes the schedule; its occurrence history cascades away."""
        with self.lock, closing(self._conn()) as db, db:
            db.execute("DELETE FROM schedules WHERE id=?", (schedule_id,))

    def mark_occurrence(self, occurrence_key, state):
        """Track occurrence lifecycle: 'queued' -> 'dispatched' once its job
        is claimed (or 'skipped' when the job was cancelled before running)."""
        with self.lock, closing(self._conn()) as db, db:
            db.execute("UPDATE occurrences SET state=? WHERE occurrence_key=?",
                       (state, occurrence_key))

    def occurrences(self, state=None, limit=200):
        sql = "SELECT * FROM occurrences"
        args = ()
        if state:
            sql += " WHERE state=?"
            args = (state,)
        with closing(self._conn()) as db:
            return [dict(r) for r in db.execute(sql + " ORDER BY due_utc LIMIT ?", args + (limit,))]

    def enqueue_due(self, now_ts):
        """Materialise due occurrences as durable jobs. One transaction per
        due schedule: occurrence row (UNIQUE dedup key) + job + job.submitted
        event commit together, so a crash between scheduling and dispatch can
        neither lose a dispatch nor duplicate it. Repeat schedules advance to
        the next due time; one-shot schedules are disabled after firing.
        Returns the list of {schedule_id, occurrence_id, occurrence_key, job_id}
        actually created (empty on duplicate delivery)."""
        from datetime import timedelta
        now_iso = _iso_utc(now_ts)
        created = []
        with self.lock, closing(self._conn()) as db, db:
            rows = db.execute(
                "SELECT * FROM schedules WHERE enabled=1 AND due_utc<=? "
                "ORDER BY due_utc", (now_iso,)).fetchall()
            for sch in rows:
                key = f"{sch['id']}@{sch['due_utc']}"
                occ_id = _tid()
                cur = db.execute(
                    "INSERT OR IGNORE INTO occurrences(id,schedule_id,occurrence_key,"
                    "due_utc,state,job_id,created_utc) "
                    "VALUES(?,?,?,?, 'queued', NULL, ?)",
                    (occ_id, sch["id"], key, sch["due_utc"], now_utc()))
                if cur.rowcount == 0:
                    continue            # duplicate delivery: already queued
                jid = _tid()
                ts = now_utc()
                args = {"schedule_id": sch["id"], "occurrence_key": key,
                        "instruction": sch["instruction"],
                        "speak": bool(sch["speak"])}
                db.execute(
                    "INSERT INTO jobs(id,kind,status,priority,created_utc,updated_utc) "
                    "VALUES(?, 'scheduled.run', 'queued', 0, ?, ?)",
                    (jid, ts, ts))
                db.execute(
                    "INSERT INTO events(job_id,type,payload,created_utc) "
                    "VALUES(?, 'job.submitted', ?, ?)",
                    (jid, json.dumps({"kind": "scheduled.run", "arguments": args}), ts))
                db.execute("UPDATE occurrences SET job_id=? WHERE id=?", (jid, occ_id))
                if sch["kind"] == "repeat":
                    nxt = (datetime.fromisoformat(sch["due_utc"].replace("Z", "+00:00"))
                           + timedelta(seconds=sch["every_secs"]))
                    db.execute(
                        "UPDATE schedules SET due_utc=?, updated_utc=? WHERE id=?",
                        (nxt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
                         ts, sch["id"]))
                else:
                    db.execute("UPDATE schedules SET enabled=0, updated_utc=? WHERE id=?",
                               (ts, sch["id"]))
                created.append({"schedule_id": sch["id"], "occurrence_id": occ_id,
                                "occurrence_key": key, "job_id": jid,
                                "due_utc": sch["due_utc"]})
        return created
