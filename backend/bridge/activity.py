"""Bounded per-turn activity. Never serialize shell source, document text or raw errors."""
import asyncio
import hashlib
import json
import re
import secrets
import time
from copy import deepcopy

from loguru import logger

from core import trace
from experience.store import SECRET
from skills.protection import credential
from .graph import PRIVATE
from .signals import receipts

READS = {"get_file_info", "list_directory", "read_file", "get_system_info", "list_tasks", "get_datetime"}
PURPOSE = {
    "get_file_info": "Check the file and its metadata",
    "read_file": "Inspect the requested file",
    "list_directory": "Inspect folder contents",
    "search_files": "Locate matching files",
    "run_shell": "Run a shell command", "run_command": "Run a shell command",
    "run_python": "Run Python", "start_process": "Start a background job",
    "read_process": "Check background output", "write_file": "Save a file",
    "write_code_file": "Save source code", "edit_file": "Apply an exact edit",
    "create_task": "Record work for later", "open_app_or_url": "Open an application or link",
}
ERRORS = (
    (r"filenotfounderror|cannot find path|no such file|path (?:not found|does not exist)|file not found|winerror 2\b",
     "File or path not found.", "Check the folder and exact filename."),
    (r"commandnotfoundexception|not recognized as|command not found|application not found",
     "Executable not found.", "Look up the installed application and verify its location."),
    (r"permissionerror|access is denied|permission denied|winerror 5\b",
     "Access denied.", "Check access to the requested location."),
    (r"modulenotfounderror|importerror", "Python import failed.", "Check the interpreter and installed packages."),
    (r"syntaxerror|parsererror", "Script syntax error.", "Check the script and quoting."),
    (r"winerror 32|sharing violation|being used by another process",
     "Windows file lock.", "Close the application holding the file before retrying."),
    (r"winerror 112|no space left", "Insufficient disk space.", "Check free space on the destination drive."),
    (r"execution timed out", "Command timed out.", "Check for partial output before running it again."),
    (r"wrong model source", "Different model source rejected.", "Use the original filename and format."),
)


def location(value):
    if not isinstance(value, str) or not value or len(value) > 320:
        return ""
    if PRIVATE.search(value) or SECRET.search(value) or credential(value) or re.search(r'[\x00-\x1f]|://', value):
        return ""
    return value


async def publish(message):
    from .server import bridge
    try:
        await bridge.broadcast(message)
    except Exception as exc:
        # Reporting must never turn a completed mutation into a failed call.
        logger.debug("Activity broadcast skipped: {}", type(exc).__name__)


def describe(row, result):
    msg = str(getattr(result, "message", "") or "")
    data = getattr(result, "data", None)
    data = data if isinstance(data, dict) else {}
    status = getattr(result.status, "value", result.status)
    if status == "needs_confirmation":
        status = "pending"
    summary = receipts([dict(tool=row["tool"], status=status, message=msg)])[0]
    row.update(status=summary["status"], detail=summary["detail"])
    if row["status"] == "error":
        error = msg[:500] + "\n" + str(data.get("stderr", ""))[-2000:]
        for pattern, label, advice in ERRORS:
            if re.search(pattern, error, re.I):
                row.update(detail=label, advice=advice)
                break
        if msg.startswith("Command cancelled"):
            row.update(status="cancelled", detail="The foreground command was stopped.")
    if type(data.get("returncode")) is int:
        row["exit_code"] = data["returncode"]
    if row["status"] != "success":
        return
    if row["tool"] in {"run_shell", "run_command", "run_python"}:
        row["detail"] = "Process exited successfully. Output verification is separate."
    elif row["tool"] == "start_process":
        row["detail"] = "Process started. Completion has not been checked."
    elif row["tool"] == "read_process" and data.get("returncode") is None:
        row["detail"] = "Process is still running."
    elif row["tool"] == "open_app_or_url" and data.get("path"):
        row["detail"] = "Executable located without launching."
    elif msg.startswith("Already completed earlier"):
        row["detail"] = "Previously completed. Skipped duplicate."
    archive = data.get("archive")
    if isinstance(archive, dict) and archive.get("verified"):
        row["detail"] = f"Archive verified. {archive.get('entry_count')} entries, {archive.get('matching_count')} matching models."
    for key in ("path", "destination", "backup_path", "backup"):
        path = location(data.get(key))
        if path and path != row.get("input"):
            row["output"] = path
            break


class Timeline:
    def __init__(self, turn_id):
        self.id = turn_id
        self.rows = []
        self.retry = {}
        self.failed = {}

    async def update(self, row):
        await publish(dict(type="activity.step", id=self.id, step=dict(row)))

    async def execute(self, registry, name, args, *, synthetic=None, retry_of=None):
        purpose = PURPOSE.get(name, name.replace("_", " ").capitalize())
        if name == "open_app_or_url" and str(args.get("target", "")).lower().startswith("resolve:"):
            purpose = "Locate an installed application"
        step = len(self.rows) + 1
        row = dict(seq=step, tool=name, purpose=purpose, status="running",
                   attempt=1 + sum(r["tool"] == name for r in self.rows),
                   started=round(time.time()*1000))
        source = args.get("path") or args.get("source") or args.get("root") or args.get("cwd")
        if location(source):
            row["input"] = source
        if location(args.get("destination")):
            row["output"] = args["destination"]
        key = (name, hashlib.sha256(json.dumps(args, sort_keys=True, default=str).encode()).digest())
        previous = self.failed.get(key)
        if previous or retry_of:
            row["retry_of"] = retry_of or previous
        self.rows.append(row)
        await self.update(row)
        start = time.perf_counter()
        try:
            result = synthetic if synthetic is not None else await trace.execute(registry, name, args)
        except BaseException as exc:
            row.update(status="cancelled" if isinstance(exc, asyncio.CancelledError) else "error",
                       detail="Execution interrupted.", ms=round((time.perf_counter()-start)*1000))
            await self.update(row)
            raise
        row["ms"] = round((time.perf_counter()-start)*1000)
        try:
            describe(row, result)
            if row["status"] == "error":
                self.failed[key] = step
                if synthetic is None and name in READS and (not source or location(source)):
                    nonce = secrets.token_urlsafe(18)
                    self.retry[nonce] = (name, deepcopy(args), step)
                    row["retry_id"] = nonce
            elif row["status"] == "success" and (previous or retry_of):
                self.failed.pop(key, None)
                row["recovered"] = True
        except Exception:
            row.update(status=getattr(result.status, "value", "error"), detail="Details unavailable.")
        await self.update(row)
        return result
