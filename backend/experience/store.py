import hashlib
import json
import re
import unicodedata
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import RLock
from uuid import uuid4

from loguru import logger
from memory.long_term import _terms
from rules.store import atomic, now, writer

SCOPES = ("workflow", "temporary", "preference", "project_rule", "general_rule", "incorrect_info")
TEXT = ("task", "context", "action", "outcome", "error", "correction", "improvement", "project")
FIELDS = set(TEXT) | set("id confidence source approval scope conditions created_at reviewed_at flags".split())
SECRET = re.compile(
    r"(?i)(?:\b|_)(?:api[ _-]?key|password|passwd|passphrase|pwd|(?:access|refresh|auth|id)?[ _-]?token|"
    r"secret|bearer|authorization|private[ _-]?key|client[ _-]?secret)s?\b|"
    r"\b(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-|AKIA|AIza|eyJ)[\w.-]{6,}|"
    r"://[^/\s]+:[^/\s]+@|[a-z0-9_+/=-]{24,}|(?=[a-z0-9_-]{16,})(?=[a-z0-9_-]*\d)(?=[a-z0-9_-]*[a-z])[a-z0-9_-]{16,}")


def clean(value):
    if not isinstance(value, str):
        raise ValueError("Expected text")
    if SECRET.search(unicodedata.normalize("NFKC", value)):
        raise ValueError("Possible secret refused")
    if len(value) > 300:
        raise ValueError("Experience text limited to 300 characters")
    return value.strip()


def normalized(text):
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", text).casefold()))


def terms(row):
    return _terms(" ".join([row["task"], row["correction"], row["improvement"], *row["conditions"]]))


def active(row):
    return row["scope"] != "temporary" or (
        datetime.now(timezone.utc) - datetime.fromisoformat(row["created_at"]) < timedelta(hours=24))


def flag(rows, current):
    if current["source"] == "tool_recovery" or not active(current):
        return
    keys = terms(current)
    related = [other for other in rows if other["source"] != "tool_recovery" and other["approval"] != "rejected" and active(other)
               and (other is current or len(keys & terms(other)) >= 3)]
    if len(related) >= 3:
        for other in related:
            if "recurring" not in other["flags"]:
                other["flags"].append("recurring")
    if current["approval"] == "approved":
        for other in related:
            if other["approval"] == "approved" and normalized(other["improvement"]) != normalized(current["improvement"]):
                for item in (current, other):
                    if "possible_conflict" not in item["flags"]:
                        item["flags"].append("possible_conflict")


def validate(row):
    if not isinstance(row, dict) or set(row) != FIELDS:
        raise ValueError("Invalid experience fields")
    for key in TEXT:
        clean(row[key])
    if not isinstance(row["conditions"], list) or len(row["conditions"]) > 12:
        raise ValueError("At most 12 keywords")
    for word in row["conditions"]:
        if not clean(word) or len(word) > 48:
            raise ValueError("Invalid keyword")
    if (not re.fullmatch("[a-f0-9]{32}", row["id"]) or row["scope"] not in SCOPES
            or type(row["confidence"]) not in (float, int) or not 0 <= row["confidence"] <= 1
            or row["source"] not in ("user_correction", "tool_failure", "tool_recovery")
            or row["approval"] not in ("pending", "approved", "rejected")
            or not isinstance(row["flags"], list) or set(row["flags"]) - {"recurring", "possible_conflict"}):
        raise ValueError("Invalid experience metadata")
    for field in ("created_at", "reviewed_at"):
        if field == "reviewed_at" and row[field] is None and row["approval"] == "pending":
            continue
        if datetime.fromisoformat(row[field]).tzinfo is None:
            raise ValueError("Missing timezone")


def decode(payload):
    doc = json.loads(payload)
    if (not isinstance(doc, dict) or type(doc.get("revision")) is not int or doc["revision"] < 1
            or not isinstance(doc.get("records"), list) or len(doc["records"]) > 1000):
        raise ValueError("Invalid experience store")
    for row in doc["records"]:
        validate(row)
    if len({row["id"] for row in doc["records"]}) != len(doc["records"]):
        raise ValueError("Duplicate IDs")
    return doc["revision"], doc["records"]


class ExperienceStore:
    def __init__(self, data, project):
        self.root = Path(data) / "experience"
        self.path = self.root / "experiences.json"
        self.history = self.root / "history"
        self.project = project
        self.lock = RLock()
        self.stamp = False
        self.refresh()

    def refresh(self):
        with self.lock:
            try:
                st = self.path.stat()
                stamp = st.st_mtime_ns, st.st_size, st.st_ino
            except FileNotFoundError:
                stamp = None
            if stamp == self.stamp:
                return
            self.corrupt = False
            self.revision, self.rows = 0, []
            if stamp is not None:
                try:
                    self.revision, self.rows = decode(self.path.read_bytes())
                except (ValueError, TypeError, OSError, RecursionError):
                    logger.warning("Experience file unreadable. Writes disabled. Checking history.")
                    self.corrupt = True
                    for _, version in self.versions():
                        self.revision, self.rows = version
                        logger.warning("Using experience revision {}", self.revision)
                        break
            self.stamp = stamp

    def versions(self, pruning=False):
        retained = 0
        for path in sorted(self.history.glob("experience-*.json"), reverse=True):
            match = re.fullmatch(r"experience-(\d{20})-([a-f0-9]{64})\.json", path.name)
            if not match or path.is_symlink():
                continue
            if pruning and retained < 20:
                retained += 1
                continue
            try:
                payload = path.read_bytes()
                if hashlib.sha256(payload).hexdigest() == match[2]:
                    if pruning:
                        yield path, None
                        continue
                    version = decode(payload)
                    if version[0] == int(match[1]):
                        yield path, version
            except (ValueError, TypeError, OSError, RecursionError):
                continue

    def _save(self, rows):
        if self.corrupt:
            raise ValueError("Corrupt experiences.json preserved. Read-only recovery.")
        if len(rows) > 1000:
            raise ValueError("Maximum 1000 experiences")
        payload = json.dumps(dict(revision=self.revision + 1, records=rows), allow_nan=False).encode()
        if self.revision:
            original = self.path.read_bytes()
            self.history.mkdir(exist_ok=True)
            digest = hashlib.sha256(original).hexdigest()
            target = self.history / f"experience-{self.revision:020d}-{digest}.json"
            if not target.exists():
                atomic(target, original)
            elif target.read_bytes() != original:
                raise ValueError("History mismatch")
        atomic(self.path, payload)
        self.stamp = False
        self.refresh()
        for path, _ in self.versions(pruning=True):
            try:
                path.unlink()
            except OSError:
                logger.warning("Expired experience snapshot retained")

    def record(self, *, source, task, correction="", improvement="", context="", action="", outcome="",
               error="", scope="preference", conditions=None, confidence=0.5, project=None):
        row = dict(id=uuid4().hex, task=task, correction=correction, improvement=improvement, context=context,
                   action=action, outcome=outcome, error=error, scope=scope, confidence=confidence,
                   conditions=[] if conditions is None else deepcopy(conditions), source=source,
                   approval="pending", created_at=now(), reviewed_at=None, flags=[],
                   project=self.project if project is None else project)
        validate(row)
        if source == "tool_recovery" and (scope != "workflow" or not action or not improvement):
            raise ValueError("Missing recovery details")
        if source == "user_correction" and not normalized(correction):
            raise ValueError("Missing correction")
        if source == "tool_failure" and not (action.strip() and error.strip()):
            raise ValueError("Missing failure details")
        with self.lock, writer(self.root):
            self.refresh()
            for old in reversed(self.rows):
                if old["source"] != source:
                    continue
                if (source == "tool_recovery" and old["project"] == row["project"]
                        and old["action"] == action and old["error"] == error):
                    return None
                if source == "user_correction" and normalized(old["correction"]) == normalized(correction):
                    return None
                if source == "tool_failure" and old["action"] == action and (
                        datetime.now(timezone.utc) - datetime.fromisoformat(old["created_at"]) < timedelta(hours=1)):
                    return None
            rows = deepcopy(self.rows) + [row]
            flag(rows, row)
            self._save(rows)
            return deepcopy(row)

    def search(self, query, limit=5, *, recovery_error=None):
        keys = _terms(query)
        if not keys:
            return []
        with self.lock:
            self.refresh()
            ranked = []
            query_words = set(normalized(query).replace("_", " ").split())
            for row in self.rows:
                if recovery_error is not None and (
                        row["source"] != "tool_recovery" or row["outcome"] != "matching rerun passed"
                        or row["error"] != recovery_error):
                    continue
                if row["approval"] != "approved" or not active(row):
                    continue
                if row["scope"] in ("workflow", "project_rule", "temporary") and row["project"] != self.project:
                    continue
                if row["source"] == "tool_recovery":
                    if row["project"] != self.project:
                        continue
                    if row["outcome"] == "matching rerun passed":
                        if not query_words.intersection({"tests","test","pytest","unittest","testing"}):
                            continue
                        kind = normalized(row["error"])
                        if kind != "test failure" and kind not in query_words:
                            continue
                    elif not set(row["action"].split("_")) <= query_words:
                        continue
                hits = len(keys & terms(row)) + int(row["source"] == "tool_recovery")
                if hits:
                    ranked.append((hits, row["confidence"], row["created_at"], row))
            ranked.sort(key=lambda item: item[:3], reverse=True)
            return [{"scope": row["scope"], "lesson": (row["improvement"] or row["correction"]
                                                       or row["error"])[:180]}
                    for *_, row in ranked[:max(0, min(limit, 5))]]
