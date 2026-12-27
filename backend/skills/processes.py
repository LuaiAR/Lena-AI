"""Shared foreground runner and named, bounded background jobs."""
import atexit
import contextvars
import time
import os
import subprocess
import sys
import threading
from collections import deque
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import psutil
from core.config import settings
from .file_tools import tool, S, I, ok
from .base import SkillResult, SkillResultStatus as Status

TOOLS = [
    tool("get_datetime", tz=S),
    tool("start_process", "command name", command=S, cwd=S, name=S),
    tool("read_process", "name", name=S, tail_lines=I),
    tool("stop_process", "name", name=S),
    tool("kill_process", "pid", pid=I),
]
JOBS = {}
LOCK = threading.RLock()
foreground = contextvars.ContextVar("foreground_process", default=None)


def command(args):
    shell = args.get("shell", "powershell" if os.name == "nt" else "bash")
    text = args["command"]
    if shell == "cmd":
        if os.name != "nt":
            raise ValueError("cmd requires Windows")
        # cmd parses its own quoting. list2cmdline would backslash-escape inner quotes.
        return 'cmd.exe /d /s /c "chcp 65001 >nul & ' + text + '"'
    if shell == "powershell":
        return ["powershell.exe" if os.name == "nt" else "pwsh", "-NoProfile", "-NonInteractive",
                "-Command", "[Console]::OutputEncoding=[Text.UTF8Encoding]::new(); " + text]
    if shell == "bash":
        return ["bash", "-c", text]
    raise ValueError("Unknown shell")


def launch(argv, cwd, background=False):
    return subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        stderr=subprocess.STDOUT if background else subprocess.PIPE,
        env=dict(os.environ, PYTHONUTF8="1"), encoding="utf-8", errors="replace")


def kill_tree(pid):
    if pid <= 0 or pid == os.getpid():
        raise ValueError("Invalid process target")
    try:
        root = psutil.Process(pid)
        children = root.children(recursive=True)
    except psutil.NoSuchProcess:
        return
    for proc in [root, *reversed(children)]:
        try:
            proc.kill()
        except psutil.NoSuchProcess:
            pass


def run(name, args):
    if name == "run_python":
        argv = [settings.PYTHON_EXE or sys.executable, "-X", "utf8"]
        if args.get("path"):
            argv.append(str(Path(args["path"]).expanduser().resolve()))
        elif args.get("code"):
            argv.extend(["-c", args["code"]])
        else:
            raise ValueError("Provide either path or code")
        argv.extend(args.get("args", []))
    else:
        argv = command(args)
    extended, cancel, deadline = foreground.get() or (False, None, None)
    maximum = max(600, settings.LONG_COMMAND_SECONDS) if extended else 600
    default = settings.LONG_COMMAND_SECONDS if extended else 60
    timeout = min(maximum, max(0.1, float(args.get("timeout", default))))
    end = time.perf_counter() + timeout
    if deadline is not None:
        end = min(end, deadline)
    if end <= time.perf_counter() or (cancel and cancel.is_set()):
        return SkillResult(status=Status.ERROR, message="Command cancelled before launch")
    proc = launch(argv, args.get("cwd"))
    expired = cancelled = False
    while True:
        remaining = end - time.perf_counter()
        cancelled = bool(cancel and cancel.is_set())
        if cancelled or remaining <= 0:
            expired = not cancelled
            break
        try:
            out, err = proc.communicate(timeout=min(.25, remaining) if cancel else remaining)
            break
        except subprocess.TimeoutExpired:
            continue
    if expired or cancelled:
        kill_tree(proc.pid)
        out, err = proc.communicate(timeout=5)
    def clip(s):
        return s if len(s) <= 6000 else s[:3000] + s[-3000:]
    return SkillResult(status=Status.ERROR if expired or cancelled or proc.returncode else Status.SUCCESS,
        message="Command cancelled" if cancelled else "Execution timed out" if expired else f"Exit code {proc.returncode}",
        data=dict(stdout=clip(out), stderr=clip(err), returncode=proc.returncode,
                  truncated=max(len(out), len(err)) > 6000, timed_out=expired))


def drain(proc, lines):
    with proc.stdout:
        while line := proc.stdout.readline(4096):
            lines.append(line)


def owned(pid):
    with LOCK:
        return any(p.pid == pid and p.poll() is None for p, _, _ in JOBS.values())


def execute(tool_name, args):
    if tool_name == "get_datetime":
        now = datetime.now(ZoneInfo(args["tz"])) if args.get("tz") else datetime.now().astimezone()
        return ok(now.isoformat(), datetime=now.isoformat())
    if tool_name == "kill_process":
        kill_tree(args["pid"])
        return ok("Process stopped")
    name = args["name"]
    with LOCK:
        if tool_name == "start_process":
            if name in JOBS and JOBS[name][0].poll() is None:
                raise ValueError("Name already running")
            if len(JOBS) >= 5:
                for key, (proc, _, _) in list(JOBS.items()):
                    if proc.poll() is not None:
                        del JOBS[key]
                if len(JOBS) >= 5:
                    raise ValueError("Five processes already running")
            proc = launch(command(args), args.get("cwd"), True)
            lines = deque(maxlen=500)
            reader = threading.Thread(target=drain, args=(proc, lines), daemon=True)
            reader.start()
            JOBS[name] = proc, lines, reader
            return ok("Started", pid=proc.pid, name=name)
        if name not in JOBS:
            raise ValueError("Unknown process name")
        proc, lines, reader = JOBS[name]
        if tool_name == "stop_process":
            if proc.poll() is None:
                kill_tree(proc.pid)
                proc.wait(timeout=5)
            del JOBS[name]
            return ok("Stopped")
        if proc.poll() is not None:
            reader.join(timeout=1)
        tail = max(1, args.get("tail_lines", 50))
        return ok("Process output", stdout="".join(list(lines)[-tail:]), returncode=proc.returncode)


@atexit.register
def shutdown():
    with LOCK:
        for name in list(JOBS):
            execute("stop_process", {"name": name})
