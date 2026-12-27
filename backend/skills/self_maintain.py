from . import engine
import asyncio
import tempfile
from threading import Lock
import os
import py_compile
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

import httpx
from loguru import logger

from core.config import settings
from .protection import check_edit
from .base import BaseSkill, SkillResult, SkillResultStatus
from .registry import skill_registry
from . import trust

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BACKEND_DIR.parent
CUSTOM_SKILLS_DIR = BACKEND_DIR / "skills" / "custom"

BACKUP_DIR = settings.DATA_DIR / "backups"
restart_requested = None
_patch_lock = Lock()


def custom_path(name):
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]*", name) or name.lower() == "__init__":
        raise ValueError("Expected a custom skill basename")
    path = CUSTOM_SKILLS_DIR / (name + ".py")
    if path.is_symlink() or path.resolve() != path.absolute():
        raise ValueError("Linked custom skill refused")
    return path


def load_custom_skill_file(file_path: Path) -> str:
    path = custom_path(file_path.stem)
    if path != file_path:
        raise ValueError("Invalid custom path")
    source = path.read_bytes()
    if trust.entries().get(path.name) != trust.digest(source):
        raise ValueError("Skipped untrusted or modified custom skill")
    m = engine.manifest(path.stem)
    engine.verify(path, source, m)
    if not skill_registry._register(engine.ReviewedSkill(path, m)):
        raise ValueError("Registration conflict")
    return m["name"]


class SelfMaintainSkill(BaseSkill):
    name = "self_maintain"
    description = "Learn and hot-load new skills live, diagnose logs, safely patch own files, and restart"
    version = "0.3.0"

    def get_tools(self) -> List[Dict[str, Any]]:
        string = {"type": "string"}
        extra = [{"type": "function", "function": {"name": name, "description": desc,
                 "parameters": {"type": "object", "properties": props, "required": list(props)}}}
                 for name, desc, props in (
                     ("propose_skill", "Suggest a pending workflow without creating code.",
                      {"tools": {"type": "array", "items": string}, "description": string}),
                     ("test_skill", "Run a trusted skill's validation cases after approval.", {"skill_name": string}),
                     ("rollback_skill", "Restore a reviewed skill version after approval.",
                      {"skill_name": string, "version": {"type": "integer"}}))]
        return extra + [
            {"type": "function", "function": {
                "name": "trust_custom_skill",
                "description": "Review, trust and activate an existing custom Python skill by basename.",
                "parameters": {"type": "object", "properties": {"skill_name": {"type": "string"}},
                               "required": ["skill_name"]},
            }},
            {
                "type": "function",
                "function": {
                    "name": "create_skill",
                    "description": (
                        "Learn a brand-new skill by writing a Python BaseSkill subclass into skills/custom/<skill_name>.py "
                        "and hot-loading it into the active tool registry immediately (no restart required). "
                        "Import BaseSkill, SkillResult, SkillResultStatus from skills.base."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "skill_name": {
                                "type": "string",
                                "description": "Snake_case module name (e.g. 'currency_converter' or 'youtube_trends')",
                            },
                            "manifest": {"type": "object", "required": engine.FIELDS,
                                         "description": "Use lists for triggers, required_tools, permissions, steps and expected_outputs. Validation is a list of {tool, arguments, expect} cases."},
                            "code": {
                                "type": "string",
                                "description": (
                                    "Complete valid Python code defining one BaseSkill subclass with name, description, "
                                    "get_tools(), and async execute(tool_name, arguments) -> SkillResult."
                                ),
                            },
                        },
                        "required": ["skill_name", "code", "manifest"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "diagnose_self",
                    "description": "Check Lena health: scan recent error logs, check llama-server, and verify Python syntax.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "log_lines": {
                                "type": "integer",
                                "default": 40,
                            }
                        },
                        "required": [],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "patch_own_file",
                    "description": "Safely update a file inside backend/ with automatic backup and py_compile rollback.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "relative_path": {"type": "string"},
                            "new_content": {"type": "string"},
                            "reason": {"type": "string"},
                        },
                        "required": ["relative_path", "new_content", "reason"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "rollback_file",
                    "description": "Restore the most recent backup of a file in backend/.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "relative_path": {"type": "string"}
                        },
                        "required": ["relative_path"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "restart_self",
                    "description": "Restart Lena background services cleanly. Confirm with user first.",
                    "parameters": {
                        "type": "object",
                        "properties": {},
                    },
                },
            },
        ]

    async def execute(self, tool_name: str, arguments: Dict[str, Any]) -> SkillResult:
        try:
            if tool_name == "propose_skill":
                key = engine.propose(settings.DATA_DIR, arguments["tools"], arguments["description"])
                return SkillResult(status=SkillResultStatus.SUCCESS, message="Pending proposal", data={"id": key})
            if tool_name in engine.REVIEW:
                return SkillResult(status=SkillResultStatus.ERROR, message="Local registry approval required.")
            elif tool_name == "diagnose_self":
                return self._diagnose_self(arguments.get("log_lines", 40))
            elif tool_name == "patch_own_file":
                return await asyncio.to_thread(self._patch_own_file,
                    arguments["relative_path"],
                    arguments["new_content"],
                    arguments.get("reason", "self-update"),
                )
            elif tool_name == "rollback_file":
                return await asyncio.to_thread(self._rollback_file, arguments["relative_path"])
            elif tool_name == "restart_self":
                if restart_requested is None:
                    raise RuntimeError("Restart unavailable outside the Lena launcher")
                result = await asyncio.to_thread(self._restart_self)
                if result.status == SkillResultStatus.SUCCESS:
                    restart_requested.set()
                return result

            return SkillResult(
                status=SkillResultStatus.ERROR,
                message=f"Unknown tool: {tool_name}",
            )

        except Exception as e:
            logger.exception(f"SelfMaintainSkill error in {tool_name}")
            return SkillResult(
                status=SkillResultStatus.ERROR,
                message=str(e),
            )

    def review_skill(self, tool, arguments):
        name = arguments["skill_name"].strip()
        if tool == "create_skill":
            if any(c in name for c in "/\\\\:") or ".." in name:
                raise ValueError("Invalid skill_name")
            name = re.sub(r"[^a-z0-9_]", "_", name.lower()).strip("_")
            target = custom_path(name)
            source = arguments["code"].encode("utf-8")
        else:
            target = custom_path(name.removesuffix(".py"))
            source = target.read_bytes()
        return target, source

    def _safe_backend_path(self, relative_path: str) -> Path:
        cleaned = relative_path.strip().replace("\\", "/")
        if cleaned.lower().startswith("backend/"):
            cleaned = cleaned[8:]
        relative = Path(cleaned)
        if relative.anchor or ".." in relative.parts:
            raise ValueError("Refused: invalid backend path.")
        target = (BACKEND_DIR / relative).resolve()
        target.relative_to(BACKEND_DIR.resolve())
        check_edit(target)
        return target

    def _diagnose_self(self, log_lines: int = 40) -> SkillResult:
        syntax_errors = []
        checked_files = 0

        for py_file in BACKEND_DIR.rglob("*.py"):
            if ".venv" in py_file.parts or "__pycache__" in py_file.parts:
                continue

            checked_files += 1

            try:
                py_compile.compile(str(py_file), doraise=True)
            except py_compile.PyCompileError as e:
                syntax_errors.append(
                    f"{py_file.relative_to(BACKEND_DIR)}: {e.msg}"
                )

        llama_ok = False

        try:
            base = getattr(settings, "LLAMA_BASE_URL", "http://127.0.0.1:8080/v1").rstrip("/")
            if base.endswith("/v1"):
                base = base[:-3]
            r = httpx.get(f"{base}/health", timeout=3.0)
            llama_ok = r.status_code == 200
        except Exception:
            llama_ok = False

        log_file = settings.LOGS_DIR / "lena.log"
        recent_issues = []

        if log_file.exists():
            lines = log_file.read_text(
                encoding="utf-8",
                errors="replace",
            ).splitlines()[-max(10, min(log_lines, 200)):]

            recent_issues = [
                ln
                for ln in lines
                if (
                    "| ERROR" in ln
                    or "| WARNING" in ln
                    or "Traceback" in ln
                )
            ]

        return SkillResult(
            status=SkillResultStatus.SUCCESS,
            message=(
                f"Checked {checked_files} files "
                f"({len(syntax_errors)} syntax errors) | "
                f"llama-server: {'online' if llama_ok else 'offline'}"
            ),
            data={
                "checked_files": checked_files,
                "syntax_errors": syntax_errors,
                "llama_server_online": llama_ok,
                "recent_issues": recent_issues[-15:],
            },
        )

    def _patch_own_file(
        self,
        relative_path: str,
        new_content: str,
        reason: str,
    ) -> SkillResult:
        with _patch_lock:
            return self._verify_patch(relative_path, new_content, reason)

    def _verify_patch(self, relative_path, new_content, reason):
        target = self._safe_backend_path(relative_path)

        if not target.exists():
            return SkillResult(
                status=SkillResultStatus.ERROR,
                message=f"File not found: {relative_path}",
            )

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        backup_name = f"{stamp}_{target.name}.bak"
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        backup_path = BACKUP_DIR / backup_name

        shutil.copy2(target, backup_path)
        try:
            target.write_text(new_content, encoding="utf-8")
            py_compile.compile(str(target), doraise=True)
            if (BACKEND_DIR / "tests").is_dir():
                with tempfile.TemporaryDirectory() as data:
                    result = subprocess.run(
                        [sys.executable, "-m", "pytest", "-x", "-q", "backend/tests",
                         "-m", "not llama and not audio"],
                        cwd=PROJECT_ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                        stderr=subprocess.STDOUT, encoding="utf-8", errors="replace", timeout=420,
                        env=dict(os.environ, LENA_DATA_DIR=data, PYTHONUTF8="1", MCP_ENABLED="false",
                                 SCHEDULER_ENABLED="false", ENABLE_RAG="false", LENA_TEST_LLAMA="0"))
                    if result.returncode:
                        raise RuntimeError(result.stdout)
        except Exception as e:
            shutil.copy2(backup_path, target)

            return SkillResult(
                status=SkillResultStatus.ERROR,
                message=f"Verification failed. Rolled back {relative_path}. {e}",
                data={"output": (e.stdout or b"").decode("utf-8", "replace")
                      if isinstance(e, subprocess.TimeoutExpired) and isinstance(e.stdout, bytes)
                      else str(getattr(e, "stdout", None) or e)},
            )

        return SkillResult(
            status=SkillResultStatus.SUCCESS,
            message=f"Updated {relative_path} and verified syntax. Backup: {backup_name}.",
            data={
                "file": relative_path,
                "backup": str(backup_path),
                "reason": reason,
            },
        )

    def _rollback_file(self, relative_path: str) -> SkillResult:
        with _patch_lock:
            return self._restore(relative_path)

    def _restore(self, relative_path):
        target = self._safe_backend_path(relative_path)
        matches = sorted(
            BACKUP_DIR.glob(f"*{target.name}.bak"),
            reverse=True,
        )

        if not matches:
            return SkillResult(
                status=SkillResultStatus.ERROR,
                message=f"No backup found for {target.name}",
            )

        latest = matches[0]
        shutil.copy2(latest, target)

        return SkillResult(
            status=SkillResultStatus.SUCCESS,
            message=f"Restored {relative_path} from {latest.name}",
            data={"restored_from": str(latest)},
        )

    def _restart_self(self) -> SkillResult:
        # The registry obtains local approval before dispatch.
        if os.getenv("LENA_SUPERVISOR"):
            return SkillResult(status=SkillResultStatus.SUCCESS, message="Supervisor restart requested.")
        launcher = PROJECT_ROOT / "scripts" / "start_lena.ps1"
        if not launcher.is_file():
            raise FileNotFoundError(launcher)
        mode = "voice" if "voice" in sys.argv else "text"
        subprocess.Popen(
            [shutil.which("pwsh.exe") or "powershell.exe", "-NoProfile", "-File", str(launcher), "-Restart",
             "-WaitForPid", str(os.getpid()), "-Mode", mode],
            cwd=PROJECT_ROOT, close_fds=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return SkillResult(status=SkillResultStatus.SUCCESS, message="Restart scheduled.")
