"""Task state is data. Nothing here dispatches work."""
import hashlib
from graphlib import CycleError, TopologicalSorter
import json
import re
import unicodedata
from copy import deepcopy
from pathlib import Path
from threading import RLock
from uuid import uuid4

from loguru import logger
from rules.store import atomic, now, writer

STATUSES = ("pending", "in_progress", "blocked", "done", "cancelled")
FIELDS = set("id title goal status parent_id depends_on blockers progress project created_at updated_at completed_at result".split())


def text(value, name, limit, required=False):
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise ValueError(f"{name} must be {'nonempty and ' if required else ''}at most {limit} characters")
    return value.strip()


def normalize(title):
    return " ".join(unicodedata.normalize("NFKC", title).casefold().split())


def append_note(row, note, stamp):
    row["progress"].append({"at": stamp, "note": text(note, "Note", 300, True)})
    row["progress"] = row["progress"][-20:]


def validate(rows):
    if not isinstance(rows, list) or len(rows) > 500:
        raise ValueError("Maximum 500 tasks")
    index = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != FIELDS:
            raise ValueError("Invalid task record")
        key = row["id"]
        if not isinstance(key, str) or not key or key in index or row["status"] not in STATUSES:
            raise ValueError("Invalid task ID or status")
        index[key] = row
        for field, limit in (("title", 120), ("goal", 500), ("result", 300)):
            text(row[field], field, limit, field == "title")
        if not all(isinstance(row[k], str) for k in ("project", "created_at", "updated_at")):
            raise ValueError("Invalid task metadata")
        if row["completed_at"] is not None and not isinstance(row["completed_at"], str):
            raise ValueError("Invalid completion date")
        if row["parent_id"] is not None and not isinstance(row["parent_id"], str):
            raise ValueError("Invalid parent ID")
        deps = row["depends_on"]
        if not isinstance(deps, list) or len(deps) > 10 or not all(isinstance(k, str) for k in deps):
            raise ValueError("Provide at most 10 dependency IDs")
        if not isinstance(row["blockers"], list):
            raise ValueError("Provide blockers as a list")
        for item in row["blockers"]:
            text(item, "Blocker", 300, True)
        if not isinstance(row["progress"], list) or len(row["progress"]) > 20:
            raise ValueError("Maximum 20 notes")
        for item in row["progress"]:
            if not isinstance(item, dict) or not isinstance(item.get("at"), str):
                raise ValueError("Invalid progress note")
            text(item.get("note"), "Note", 300, True)

    visiting, finished = set(), set()

    def visit(key):
        if key not in index:
            raise ValueError("Unknown dependency ID")
        if key in visiting:
            raise ValueError("Dependency cycle refused")
        if key not in finished:
            visiting.add(key)
            for dep in index[key]["depends_on"]:
                visit(dep)
            visiting.remove(key)
            finished.add(key)

    for key, row in index.items():
        visit(key)
        if row["parent_id"] is not None and row["parent_id"] not in index:
            raise ValueError("Unknown parent ID")
    return index


def check_plan(index):
    """Check new edges without making older task files unreadable on load."""
    graph = TopologicalSorter()
    for key, row in index.items():
        start, end = ("start", key), ("end", key)
        graph.add(start, *(("end", dep) for dep in row["depends_on"]))
        graph.add(end, start)
        parent = row["parent_id"]
        if parent is not None:
            graph.add(start, ("start", parent))
            graph.add(("end", parent), end)
    try:
        graph.prepare()
    except CycleError:
        raise ValueError("Dependency cycle through parent or subtasks refused") from None


def available(row, index):
    """A step inherits blockers and prerequisite gates from every ancestor."""
    visited = set()
    while row is not None:
        if row["id"] in visited or row["blockers"]:
            return False
        visited.add(row["id"])
        if any(index[k]["status"] != "done" for k in row["depends_on"]):
            return False
        row = index.get(row["parent_id"])
        if row and row["status"] in ("blocked", "cancelled", "done"):
            return False
    return True


def actionable(row, index, waiting=None):
    if waiting is None:
        waiting = {r["parent_id"] for r in index.values() if r["status"] not in ("done", "cancelled")}
    return row["status"] == "pending" and row["id"] not in waiting and available(row, index)


def encode(revision, rows):
    return json.dumps({"revision": revision, "tasks": rows}, separators=(",", ":")).encode()


def decode(payload):
    doc = json.loads(payload)
    if not isinstance(doc, dict) or type(doc.get("revision")) is not int or doc["revision"] < 1:
        raise ValueError("Invalid task revision")
    validate(doc.get("tasks"))
    return doc["revision"], doc["tasks"]


class TaskStore:
    def __init__(self, data):
        self.root = Path(data) / "tasks"
        self.path = self.root / "tasks.json"
        self.history = self.root / "history"
        self.lock = RLock()
        self.original = None
        self.corrupt = False
        self.revision, self.rows = 0, []
        if self.path.exists():
            try:
                self.original = self.path.read_bytes()
                self.revision, self.rows = decode(self.original)
            except (ValueError, TypeError, OSError, RecursionError):
                self.corrupt = True
                logger.warning("Unreadable tasks.json. Task writes disabled. Checking history.")
                for _, version in self.versions():
                    self.revision, self.rows = version
                    logger.warning("Recovered task revision {} in read-only mode", self.revision)
                    break
        rows = deepcopy(self.rows)
        stamp = now()
        for row in rows:
            if row["status"] == "in_progress":
                row.update(status="pending", updated_at=stamp)
                append_note(row, "interrupted by restart", stamp)
        if rows != self.rows:
            if self.corrupt:
                self.rows = rows
            else:
                self.save(rows)

    def versions(self):
        for path in sorted(self.history.glob("tasks-*.json"), reverse=True):
            match = re.fullmatch(r"tasks-(\d{20})-([0-9a-f]{64})\.json", path.name)
            if not match or path.is_symlink():
                continue
            try:
                payload = path.read_bytes()
                if hashlib.sha256(payload).hexdigest() == match[2]:
                    version = decode(payload)
                    if version[0] == int(match[1]):
                        yield path, version
            except (ValueError, TypeError, OSError, RecursionError):
                continue

    def save(self, rows):
        if self.corrupt:
            raise ValueError("Corrupt tasks.json preserved. Task memory is read-only.")
        validate(rows)
        payload = encode(self.revision + 1, rows)
        with writer(self.root):
            current = self.path.read_bytes() if self.path.exists() else None
            if current != self.original:
                raise ValueError("Task file changed externally. Reload before writing.")
            if current is not None:
                self.history.mkdir(exist_ok=True)
                digest = hashlib.sha256(current).hexdigest()
                archive = self.history / f"tasks-{self.revision:020d}-{digest}.json"
                if not archive.exists():
                    atomic(archive, current)
                elif archive.read_bytes() != current:
                    raise ValueError("Existing task history mismatch")
            atomic(self.path, payload)
            self.original = payload
            self.rows = rows
            self.revision += 1
            for i, (path, _) in enumerate(self.versions()):
                if i >= 20:
                    try:
                        path.unlink()
                    except OSError:
                        logger.warning("Could not prune an expired task revision")

    def create(self, title, goal="", project="", parent_id=None, depends_on=None):
        with self.lock:
            title = text(title, "Title", 120, True)
            for old in self.rows:
                if old["status"] == "done" and normalize(old["title"]) == normalize(title):
                    return deepcopy(old), True
            stamp = now()
            row = dict(id=uuid4().hex, title=title, goal=goal, project=project, parent_id=parent_id,
                       depends_on=[] if depends_on is None else deepcopy(depends_on), status="pending",
                       blockers=[], progress=[], created_at=stamp, updated_at=stamp, completed_at=None, result="")
            if parent_id is not None:
                parent = next((r for r in self.rows if r["id"] == parent_id), None)
                if parent is not None and not project:
                    row["project"] = parent["project"]
            index = validate(self.rows + [row])
            if parent_id and index[parent_id]["status"] in ("done", "cancelled"):
                raise ValueError("Reopen the parent before adding a step")
            if parent_id or depends_on:
                check_plan(index)
            self.save(self.rows + [row])
            return deepcopy(row), False

    def update(self, id, status=None, note=None, blockers=None, depends_on=None, *, result=None):
        with self.lock:
            rows = deepcopy(self.rows)
            row = next((x for x in rows if x["id"] == id), None)
            if not row:
                raise ValueError("Unknown task ID")
            stamp = now()
            if note is not None:
                append_note(row, note, stamp)
            for field, value in (("status", status), ("blockers", blockers), ("depends_on", depends_on)):
                if value is not None:
                    row[field] = deepcopy(value)
            index = validate(rows)
            if depends_on is not None:
                check_plan(index)
            if row["status"] in ("in_progress", "done") and any(index[k]["status"] != "done" for k in row["depends_on"]):
                raise ValueError("Finish task dependencies first")
            if status in ("in_progress", "done") and not available(row, index):
                raise ValueError("Resolve blockers and parent prerequisites first")
            if result is not None:
                row["result"] = text(result, "Result", 300, True)
            if row["status"] == "done":
                if any(child["parent_id"] == id and child["status"] not in ("done", "cancelled")
                       for child in rows):
                    raise ValueError("Finish or cancel all subtasks before completing the parent task")
                row["completed_at"] = row["completed_at"] or stamp
            else:
                row.update(completed_at=None, result="")
            row["updated_at"] = stamp
            self.save(rows)
            return deepcopy(row)

    def complete(self, id, result):
        return self.update(id, status="done", result=text(result, "Result", 300, True))

    def select(self, status=None, project=None, *, ready=False, unfinished=False):
        with self.lock:
            if status is not None and status not in STATUSES:
                raise ValueError("Invalid task status")
            index = {row["id"]: row for row in self.rows}
            waiting = {r["parent_id"] for r in self.rows if r["status"] not in ("done", "cancelled")}
            rows = [row for row in self.rows
                    if (status is None or row["status"] == status)
                    and (project is None or row["project"] == project)
                    and (not unfinished or row["status"] not in ("done", "cancelled"))
                    and (not ready or actionable(row, index, waiting))]
            return deepcopy(sorted(rows, key=lambda row: row["created_at"])[:1 if ready else 15])

    def preview(self, project=None):
        """Simulate up to five successful completions. Never persist or dispatch."""
        with self.lock:
            index = {r["id"]: dict(r) for r in self.rows}
        candidates = sorted((r for r in index.values() if r["status"] == "pending"
                             and (project is None or r["project"] == project)),
                            key=lambda r:r["created_at"])
        steps = []
        for _ in range(5):
            waiting = {r["parent_id"] for r in index.values() if r["status"] not in ("done", "cancelled")}
            ready = next((r for r in candidates if actionable(r, index, waiting)), None)
            if ready is None:
                break
            steps.append(deepcopy(ready))
            ready["status"] = "done"
        return steps
