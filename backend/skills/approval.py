"""Local approval broker. Chat messages cannot resolve requests."""

import asyncio
import json
import re
import subprocess
import sys
import threading
import time
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from pathlib import Path
from uuid import uuid4

phone_origin = ContextVar("phone_origin", default="")


def needs_approval(skill, tool, arguments=None):
    from .policy import decide

    return decide(skill, tool, arguments or {}, {}).action == "confirm"


_dismiss = ContextVar("dismiss_tk", default=None)


def _ask(payload):
    # Isolate Tk from the voice and websocket event loop, including under pythonw.
    try:
        if stop := _dismiss.get():
            with subprocess.Popen(
                [sys.executable, "-I", "-B", str(Path(__file__).resolve())],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ) as proc:
                try:
                    out, _ = proc.communicate(payload, timeout=0.25)
                except subprocess.TimeoutExpired:
                    while not stop.is_set():
                        try:
                            out, _ = proc.communicate(timeout=0.1)
                            break
                        except subprocess.TimeoutExpired:
                            continue
                    else:
                        proc.terminate()
                        return False
                return proc.returncode == 0 and out == b"ALLOW"
        result = subprocess.run(
            [sys.executable, "-I", "-B", str(Path(__file__).resolve())],
            input=payload,
            capture_output=True,
            timeout=125,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return result.returncode == 0 and result.stdout == b"ALLOW"
    except (OSError, subprocess.SubprocessError):
        return False


@dataclass
class ApprovalRequest:
    id: str
    tool: str
    summary: str
    reason: str
    risk_reason: str
    args: dict
    resolved_paths: dict
    cwd: str
    command: str
    expires_at: float
    offer_session_allow: bool
    from_phone: bool = False


def redact(value):
    if isinstance(value, dict):
        return {
            k: "[redacted]"
            if re.search(r"(?i)password|token|api[_-]?key|secret|authorization", k)
            else redact(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact(v) for v in value]
    if isinstance(value, str):
        return re.sub(
            r"(?i)((?:password|token|secret|api[_-]?key|bearer)[\s=:]+)\S+",
            r"\1[redacted]",
            value,
        )
    return value


receipt = ContextVar("approval_receipt", default=None)


class Broker:
    timeout = 120
    grace = 1

    def __init__(self):
        self.pending = {}
        self.turns = {}
        self.sessions = set()
        self.voice = None

    def respond(self, ident, choice, channel="modal"):
        if not isinstance(ident, str) or ident not in self.pending:
            return False
        req, future = self.pending[ident]
        if (
            future.done()
            or time.time() >= req.expires_at
            or choice not in ("allow_once", "deny", "allow_session")
        ):
            return False
        from .policy import OWNER_ONCE
        if (req.tool in OWNER_ONCE or getattr(req, "from_phone", False) is True) and choice != "deny" and (channel not in {"modal", "tk"} or choice != "allow_once"):
            return False
        if choice == "allow_session" and (
            not req.offer_session_allow or channel != "modal"
        ):
            return False
        future.set_result((choice, channel))
        return True

    def heard(self, ident, text):
        answer = text.strip().casefold().replace("\u2019", "'")
        if answer in ("yes", "confirm", "go ahead", "do it"):
            return self.respond(ident, "allow_once", "voice")
        if answer in ("cancel", "no", "stop", "don't"):
            return self.respond(ident, "deny", "voice")
        return False

    async def ask(self, req, scope):
        from bridge.server import bridge

        from .policy import OWNER_ONCE
        if req.tool in OWNER_ONCE or phone_origin.get():
            scope = None
        if scope and scope in self.sessions:
            return "allow_session", "session"
        future = asyncio.get_running_loop().create_future()
        from core.config import settings
        from core.trace import current_trace
        from agent.background import reviewing
        deferred = reviewing.get() is not None
        voice = self.voice if reviewing.get() is not False and req.tool not in OWNER_ONCE and not phone_origin.get() else None
        if turn := current_trace.get():
            self.turns[turn.id] = req.id
        self.pending[req.id] = req, future
        choice, channel = "deny", "timeout"
        tasks = []
        modal = False

        stop = threading.Event()

        async def fallback():
            _dismiss.set(stop)
            payload = dict(asdict(req), rule_warning=req.reason)
            allowed = await asyncio.to_thread(
                _ask, json.dumps(payload, indent=2, default=str).encode("ascii")
            )
            self.respond(req.id, "allow_once" if allowed else "deny", "tk")

        try:
            async with asyncio.timeout(self.timeout):
                until = time.monotonic() + (self.timeout if deferred else self.grace)
                while not bridge.clients and time.monotonic() < until:
                    await asyncio.sleep(0.05)
                modal = bool(bridge.clients)
                if modal:
                    await bridge.broadcast(dict(type="approval.request", voice_confirm=bool(voice and settings.VOICE_CONFIRM and bridge.mic_enabled), **asdict(req)))
                elif not deferred:
                    tasks.append(asyncio.create_task(fallback()))
                if voice:
                    tasks.append(asyncio.create_task(voice(req)))
                choice, channel = await future
                if choice == "allow_session":
                    self.sessions.add(scope)
                return choice, channel
        except TimeoutError:
            return "deny", "timeout"
        finally:
            stop.set()
            self.pending.pop(req.id, None)
            if turn:
                self.turns.pop(turn.id, None)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if modal:
                await bridge.broadcast({"type": "approval.resolved", "id": req.id,
                                        "decision": choice, "channel": channel})
                await bridge.broadcast({"type": "approval.closed", "id": req.id})


broker = Broker()


async def approve(skill, tool, arguments, *, warning="", decision=None, paths=None):
    from core import trace

    from .policy import READS, SELF, SHELL, OWNER_ONCE, decide
    from .protection import warning_needed

    decision = decision or decide(skill, tool, arguments, paths or {})
    scope = (
        None if tool in OWNER_ONCE | SHELL | SELF | READS | {"kill_process"} else decision.scope_key
    )
    safe = redact(arguments)
    target = safe.get(
        "path",
        safe.get(
            "destination", safe.get("destination_dir", safe.get("relative_path", ""))
        ),
    )
    summary = f"{tool.replace('_', ' ').capitalize()} {target}".strip()
    if tool == "delete_path":
        summary = f"Delete {target} (move to trash)"
    reason = warning or decision.reason
    if warning_needed(arguments):
        reason += " (protected reference)"
    if origin := phone_origin.get():
        scope = None
        summary = f"Phone {origin} · {summary}"
    req = ApprovalRequest(
        uuid4().hex,
        tool,
        summary,
        reason,
        decision.reason,
        safe,
        redact(paths or {}),
        str(safe.get("cwd") or Path.cwd()),
        safe.get("command") or safe.get("code") or "",
        time.time() + broker.timeout,
        bool(scope),
        from_phone=bool(origin),
    )
    start = time.monotonic()
    with trace.span("approval_wait"):
        choice, channel = await broker.ask(req, scope)
    receipt.set(
        dict(
            decision=choice,
            channel=channel,
            wait_ms=round((time.monotonic() - start) * 1000),
        )
    )
    return choice != "deny" and tool not in ("local_rule_blocked", "local_core_review")


def _dialog():
    import tkinter as tk
    from tkinter.scrolledtext import ScrolledText

    payload = sys.stdin.buffer.read().decode("ascii")
    window = tk.Tk()
    window.title("Lena | Confirm destructive action")
    window.attributes("-topmost", True)
    request = json.loads(payload)
    if request.get("rule_warning"):
        line = " ".join(request["rule_warning"].split())
        tk.Label(
            window, text="Rule warning: " + line[:180], wraplength=650, fg="darkred"
        ).pack(pady=4)
    if request.get("protected_reference"):
        tk.Label(
            window,
            text="Warning: This request mentions protected files, custom skills or their trust manifest.",
            fg="darkred",
            font=("Segoe UI", 11, "bold"),
        ).pack(pady=6)
    preview = request.get("tool") == "local_core_review"
    blocked = request.get("tool") == "local_rule_blocked"
    tk.Label(
        window,
        text="Local review (read-only)"
        if preview
        else "Rule change blocked"
        if blocked
        else "Allow this destructive action once?",
        font=("Segoe UI", 15, "bold"),
    ).pack(pady=10)
    tk.Label(
        window,
        text="This may delete, overwrite or change code. Review the full request below.",
    ).pack()
    box = ScrolledText(window, width=78, height=19, wrap="char", font=("Consolas", 10))
    box.pack(fill="both", expand=True, padx=14, pady=12)
    box.insert("1.0", payload)
    box.configure(state="disabled")
    row = tk.Frame(window)
    row.pack(pady=(0, 14))

    def allow():
        sys.stdout.buffer.write(b"ALLOW")
        sys.stdout.buffer.flush()
        window.destroy()

    cancel = tk.Button(
        row, text="Close" if preview else "Cancel", width=16, command=window.destroy
    )
    cancel.pack(side="left", padx=6)
    confirm = tk.Button(
        row, text="Allow once", width=16, command=allow, state="disabled"
    )
    if not blocked and not preview:
        confirm.pack(side="left", padx=6)
        window.after(250, lambda: confirm.configure(state="normal"))
    window.after(120000, window.destroy)
    window.bind("<Escape>", lambda event: window.destroy())
    cancel.focus_set()
    window.mainloop()


if __name__ == "__main__":
    _dialog()
