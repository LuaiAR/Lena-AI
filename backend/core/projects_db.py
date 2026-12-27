"""P37 project mode: per-project working sets that survive sessions.

A project is a small persistent record (objective, last known state,
append-only decisions, referenced files, status) stored in
``data/projects/projects.json``. Task linkage is by name: tasks already
carry a ``project`` field, so nothing is duplicated here - the skill joins
at read time.

The store reloads from disk on every operation (files are tiny, at most 50
projects), so multiple instances in one process never go stale. Writes go
through ``rules.store.atomic`` with the shared writer lock.
"""
import json
from copy import deepcopy
from pathlib import Path
from threading import RLock

from loguru import logger

from rules.store import atomic, now, writer
from tasks.store import normalize, text

STATUSES = ("active", "paused", "done")
FIELDS = set("name objective status created_at updated_at state decisions files".split())
MAX_PROJECTS = 50
MAX_DECISIONS = 20
MAX_FILES = 30


def _project_key(name):
    return normalize(name)[:80]


def validate(rows):
    if not isinstance(rows, list) or len(rows) > MAX_PROJECTS:
        raise ValueError(f"Maximum {MAX_PROJECTS} projects")
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != FIELDS:
            raise ValueError("Invalid project record")
        key = _project_key(row["name"])
        if not key or key in seen:
            raise ValueError("Invalid or duplicate project name")
        seen.add(key)
        text(row["name"], "Project name", 80, True)
        text(row["objective"], "Objective", 500)
        text(row["state"], "State", 700)
        if row["status"] not in STATUSES:
            raise ValueError("Project status must be active, paused or done")
        decisions = row["decisions"]
        if not isinstance(decisions, list) or len(decisions) > MAX_DECISIONS:
            raise ValueError(f"Keep at most {MAX_DECISIONS} decisions per project")
        for item in decisions:
            if not isinstance(item, dict) or set(item) != {"at", "text"}:
                raise ValueError("Invalid decision entry")
            text(item["text"], "Decision", 300, True)
            if not isinstance(item["at"], str):
                raise ValueError("Invalid decision date")
        files = row["files"]
        if not isinstance(files, list) or len(files) > MAX_FILES or \
                not all(isinstance(f, str) for f in files):
            raise ValueError(f"Reference at most {MAX_FILES} files per project")
        for field in ("created_at", "updated_at"):
            if not isinstance(row[field], str) or not row[field]:
                raise ValueError("Invalid project timestamp")


class ProjectsDB:
    """JSON-backed working-set store. Every operation is thread-safe."""

    def __init__(self, data_dir):
        self.root = Path(data_dir) / "projects"
        self.path = self.root / "projects.json"
        self._lock = RLock()

    # -- persistence -------------------------------------------------------
    def _load(self):
        if not self.path.exists():
            return []
        try:
            rows = json.loads(self.path.read_text(encoding="utf-8"))
            validate(rows)
            return rows
        except Exception as exc:
            logger.warning(f"Project store unreadable ({exc}); starting fresh in memory")
            return []

    def _save(self, rows):
        validate(rows)
        self.root.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(rows, ensure_ascii=False, indent=1).encode("utf-8")
        with writer(self.root):
            if self.path.exists():
                archive = self.path.with_suffix(".bak")
                try:
                    atomic(archive, self.path.read_bytes())
                except OSError:
                    pass
            atomic(self.path, payload)

    # -- reads -------------------------------------------------------------
    def get(self, name):
        key = _project_key(name)
        with self._lock:
            return next((deepcopy(row) for row in self._load()
                         if _project_key(row["name"]) == key), None)

    def all(self, status=None):
        with self._lock:
            rows = self._load()
        if status:
            rows = [row for row in rows if row["status"] == status]
        return [deepcopy(row) for row in sorted(rows, key=lambda r: r["updated_at"], reverse=True)]

    # -- writes ------------------------------------------------------------
    def upsert(self, name, objective=None, state=None, status=None,
               decisions=None, files=None):
        """Create or update a project. Returns (row, created)."""
        key = _project_key(name)
        if not key:
            raise ValueError("Project name must be nonempty and at most 80 characters")
        with self._lock:
            rows = self._load()
            row = next((r for r in rows if _project_key(r["name"]) == key), None)
            created = row is None
            if created:
                if len(rows) >= MAX_PROJECTS:
                    raise ValueError(f"Maximum {MAX_PROJECTS} projects reached")
                row = {"name": text(name, "Project name", 80, True),
                       "objective": "", "status": "active",
                       "created_at": now(), "updated_at": now(),
                       "state": "", "decisions": [], "files": []}
                rows.append(row)
            if objective is not None:
                row["objective"] = text(objective, "Objective", 500)
            if state is not None:
                row["state"] = text(state, "State", 700)
            if status is not None:
                if status not in STATUSES:
                    raise ValueError("Project status must be active, paused or done")
                row["status"] = status
            stamp = now()
            if decisions:
                if not isinstance(decisions, (list, tuple)):
                    raise ValueError("Decisions must be a list of strings")
                for item in decisions:
                    note = text(item, "Decision", 300, True)
                    row["decisions"].append({"at": stamp, "text": note})
                row["decisions"] = row["decisions"][-MAX_DECISIONS:]
            if files:
                if not isinstance(files, (list, tuple)):
                    raise ValueError("Files must be a list of paths")
                for item in files:
                    path = text(item, "File path", 260, True)
                    if path not in row["files"]:
                        row["files"].append(path)
                row["files"] = row["files"][-MAX_FILES:]
            row["updated_at"] = stamp
            self._save(rows)
            return deepcopy(row), created
