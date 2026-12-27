"""Turn-local checks. A checklist never authorizes or dispatches a tool."""
import hashlib
import json
import ntpath
import re
from .planning import request_body

from core.config import settings

LIMIT = settings.MAX_TOOL_CALLS_PER_TURN
MUTATIONS = {"schedule_task", "cancel_scheduled", "append_file", "start_process", "stop_process", "kill_process", "move_matching_files", "edit_file", "update_task", "undo_last_change", "create_task", "create_directory", "write_file", "write_code_file",
             "move_path", "delete_path", "complete_task", "create_skill"}
STEPS = (
    (r"append", "append_file"),
    (r"edit", "edit_file"),
    (r"(?:find|search for) (?:a |the )?(?:file|function)", "search_files"),
    (r"(?:create|make) (?:a |the |new )*(?:folder|directory)", "create_directory"),
    (r"(?:write|save)", "write_file"),
    (r"(?:read|show (?:me )?the contents of)", "read_file"),
    (r"list (?:the )?(?:files|directory|contents)", "list_directory"),
    (r"list (?:my |the )?tasks", "list_tasks"),
    (r"(?:get|check) (?:the )?system info(?:rmation)?", "get_system_info"),
    (r"move", "move_path"),
)


def checklist(text):
    body = request_body(text)
    if re.search(r"\b(?:if|unless|don't|never|without|instead|not|or)\b", body, re.I):
        return []
    # Preserve quoted paths but never parse quoted prose as additional steps.
    quotes = []
    def placeholder(match):
        quotes.append(match.group())
        return f"\x00{len(quotes)-1}\x00"
    body = re.sub(r'"[^"]*"|\x60[^\x60]*\x60', placeholder, body.replace("\x00", ""))
    parts = re.split(r"\s*(?:[,;\n]+|\b(?:and then|then|and)\b)\s*", body, flags=re.I)
    steps = []
    for part in parts:
        for pattern, name in STEPS:
            if re.match(pattern + r"\b", part, re.I):
                part = re.sub(r"\x00(\d+)\x00", lambda m: quotes[int(m[1])], part)
                paths = re.findall(r'(?:"([A-Za-z]:[\\/][^"]+)"|([A-Za-z]:[\\/][^\s",;]+))', part)
                path = ntpath.normcase(ntpath.normpath(''.join(paths[0]))) if len(paths) == 1 else ""
                if name == "read_file" and not path and steps and steps[-1][0] == "write_file" and re.match(r"read (?:it|that)\b",part,re.I):
                    path = "@previous"
                steps.append((name, path))
                break
    return steps if 2 <= len(steps) <= 8 else []


class Execution:
    def __init__(self, text):
        self.steps = checklist(text)
        self.done = []
        self.seen = set()
        self.count = 0
        self.last_key = None
        self.repeats = 0
        self.prompted = False

    def pending(self):
        return self.steps[len(self.done):]

    def summary(self):
        def labels(items):
            return ", ".join(name.replace("_", " ") for name, _ in items) or "none"
        return f"Confirmed in order: {labels(self.done)}. Still unverified: {labels(self.pending())}."

    def key(self, name, args):
        return name, hashlib.sha256(json.dumps(args, sort_keys=True, default=str).encode()).digest()

    def repeated(self, name, args):
        key = self.key(name, args)
        self.repeats = self.repeats + 1 if key == self.last_key else 1
        self.last_key = key
        return self.repeats >= 3

    def duplicate(self, name, args):
        return name in MUTATIONS and self.key(name, args) in self.seen

    def success(self, name, args):
        if name in MUTATIONS:
            self.seen.add(self.key(name, args))
        if not self.pending():
            return
        expected, target = self.pending()[0]
        if name != expected and (expected, name) != ("write_file", "write_code_file"):
            return
        path = args.get("path") or args.get("source") or ""
        actual = ntpath.normcase(ntpath.normpath(str(path))) if path else ""
        if target == "@previous":
            target = self.done[-1][1]
        if not target or target == actual:
            self.done.append((name, actual))


    def followup(self, text):
        body = request_body(text).casefold().strip(" .!?")
        if body in {"continue", "resume", "go on", "continue where we left off", "finish the rest"}:
            return "resume"
        if body in {"what's left", "what is left", "what remains", "where were we",
                    "what did you finish", "what's still pending", "what's next"}:
            return "status"
        if body in {"cancel", "stop", "forget that", "never mind", "nevermind"}:
            return "cancel"
        return ""

    def next_read(self):
        if not self.pending():
            return None, None
        name, target = self.pending()[0]
        if target == "@previous":
            target = self.done[-1][1]
        if name in {"read_file", "list_directory"} and target and ntpath.isabs(target):
            return name, target
        if name in {"get_system_info", "list_tasks"}:
            return name, None
        return None, None

    def permits_read(self, name, args):
        expected, target = self.next_read()
        if not expected or name != expected:
            return False
        if target is None:
            return True
        path = args.get("path")
        return isinstance(path, str) and ntpath.normcase(ntpath.normpath(path)) == target


class Checkpoint:
    """One bounded summary. Never persist arguments, paths, tool output or authority."""
    def __init__(self, root):
        self.path = root / "execution_checkpoint.json"
        self.previous = None
        self.disabled = False

    def load(self):
        from loguru import logger
        try:
            if self.path.is_symlink():
                raise ValueError
            if not self.path.exists():
                return None
            with self.path.open("rb") as stream:
                raw = stream.read(1025)
            if len(raw) > 1024:
                raise ValueError
            record = json.loads(raw)
            if not isinstance(record, dict) or set(record) != {"version", "steps", "confirmed"} or record["version"] != 1:
                raise ValueError
            names, count = record["steps"], record["confirmed"]
            allowed = {name for _, name in STEPS} | {"write_code_file"}
            if (type(count) is not int or not isinstance(names, list)
                    or not 0 < count < len(names) <= 8
                    or any(name not in allowed for name in names)):
                raise ValueError
            run = Execution("")
            run.steps = [(name, "") for name in names]
            run.done = run.steps[:count]
            run.restored = True
            self.previous = raw
            return run
        except (OSError, ValueError, TypeError, RecursionError):
            self.disabled = True
            logger.warning("Saved execution checkpoint unavailable. File preserved.")
            return None

    def save(self, run):
        from rules.store import atomic, writer
        from loguru import logger
        if self.disabled:
            return
        raw = None
        if run and run.done and run.pending():
            names = [name for name, _ in run.done + run.pending()]
            raw = json.dumps(dict(version=1, steps=names, confirmed=len(run.done))).encode()
        if raw == self.previous:
            return
        try:
            with writer(self.path.parent):
                if self.path.is_symlink():
                    raise ValueError
                current = None
                if self.path.exists():
                    with self.path.open("rb") as stream:
                        current = stream.read(1025)
                if current != self.previous:
                    raise ValueError
                if raw is None:
                    self.path.unlink()
                else:
                    atomic(self.path, raw)
                self.previous = raw
        except (OSError, ValueError):
            self.disabled = True
            logger.warning("Execution checkpoint could not be updated. Session memory remains available.")
