"""Versioned local policy. Never repair a corrupt primary implicitly."""
import json
import os
import tempfile
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from uuid import uuid4

from loguru import logger
from .engine import compile_rules, decide

_lock = RLock()


def now():
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def writer(root):
    root.mkdir(parents=True, exist_ok=True)
    with _lock, (root / "writer.lock").open("a+b") as handle:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        yield  # Closing the file releases the Windows lock.


def atomic(path, payload):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(payload)
            out.flush()
            os.fsync(out.fileno())
            out.close()
            os.replace(tmp, path)
        finally:
            out.close()
            tmp.unlink(missing_ok=True)


class Store:
    def __init__(self, data, project):
        self.root = Path(data) / "rules"
        self.path = self.root / "rules.json"
        self.history = self.root / "history"
        self.project = project
        self.signature = False
        self.refresh()

    def stamp(self):
        try:
            st = self.path.stat()
            return st.st_mtime_ns, st.st_size, st.st_ino
        except FileNotFoundError:
            return None

    @staticmethod
    def decode(payload):
        doc = json.loads(payload)
        if not isinstance(doc, dict) or type(doc.get("revision")) is not int or doc["revision"] < 1:
            raise ValueError("Invalid revision")
        def reject(rule, reason):
            logger.warning(reason)
            rule["enabled"] = False
        rows = doc.get("rules")
        return doc["revision"], rows, compile_rules(rows, reject)

    def refresh(self, force=False):
        with _lock:
            stamp = self.stamp()
            if not force and self.signature == stamp:
                return
            self.corrupt = False
            self.original = None
            self.revision, self.rows, self.active = 0, [], []
            if stamp is not None:
                try:
                    self.original = self.path.read_bytes()
                    self.revision, self.rows, self.active = self.decode(self.original)
                except (OSError, ValueError, TypeError, OverflowError, RecursionError):
                    self.corrupt = True
                    logger.warning("Unreadable rules.json. Writes disabled. Checking history.")
                    for file in sorted(self.history.glob("*.json"), reverse=True):
                        try:
                            self.revision, self.rows, self.active = self.decode(file.read_bytes())
                            logger.warning(f"Using rules from {file.name}")
                            break
                        except (OSError, ValueError, TypeError, OverflowError, RecursionError):
                            continue
                    else:
                        logger.warning("No valid history. Using built-in policy only.")
            self.signature = stamp

    def snapshot(self):
        with _lock:
            self.refresh()
            return self.revision, deepcopy(self.rows)

    def check(self, phase, skill, tool, args, result=None):
        self.refresh()
        return decide(self.active, phase, self.project, skill, tool, args, result)

    def historical(self, revision):
        if type(revision) is not int or revision < 1:
            raise ValueError("Invalid history revision")
        file = next(self.history.glob(f"{revision:020d}_*.json"), None)
        if not file:
            raise ValueError("History version not found")
        actual, rows, _ = self.decode(file.read_bytes())
        if actual != revision:
            raise ValueError("History revision mismatch")
        return rows

    def _commit(self, expected, rows):
        with writer(self.root):
            self.refresh(force=True)
            if self.corrupt:
                raise ValueError("Preserve corrupt rules.json and repair it manually before writing")
            if expected != self.revision:
                raise ValueError("Rules changed during review. Review again.")
            compile_rules(rows)
            payload = json.dumps({"revision": expected + 1, "rules": rows}, indent=2, allow_nan=False).encode()
            if self.original is not None:
                self.history.mkdir(exist_ok=True)
                atomic(self.history / f"{expected:020d}_{uuid4().hex}.json", self.original)
            atomic(self.path, payload)
            self.refresh(force=True)

    def audit(self, tool, args, rule, outcome, phase="pre", default="allow", *, summary=None):
        # No argument keys or values are trusted. Only structural metadata is retained.
        summary = summary or ",".join(f"{type(v).__name__}({len(v)})" if isinstance(v, (str, list, dict))
                           else type(v).__name__ for v in args.values())[:200]
        line = dict(time=now(), tool=tool, phase=phase, arguments=summary, outcome=outcome,
                    rule_id=rule["id"] if rule else None, version=rule["version"] if rule else None,
                    action=rule["action"] if rule else default)
        from core.write_behind import writes
        from skills.approval import receipt
        if phase == "pre" and default == "require_approval" and receipt.get():
            line.update(receipt.get())
            receipt.set(None)
        writes.submit(_append_audit, self.root, line)


def _append_audit(root, lines):
    with _lock:
        root.mkdir(parents=True, exist_ok=True)
        with (root / "audit.jsonl").open("a", encoding="utf-8") as stream:
            stream.writelines(json.dumps(line) + "\n" for line in lines)
