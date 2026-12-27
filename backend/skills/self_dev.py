"""Self-dev worktree flow: plan, explicit approval, isolated branch, checks, commit.

Adapted from OpenUltron's self_dev.py (Apache-2.0), reduced to a local-only
single-brain flow. Lena's own model plans the change in the main conversation;
it may only start editing after the user's explicit go is confirmed through
the local approval broker. Edits happen in a separate git worktree on a new
branch, never in the running copy. After checks (protected files, ruff on
changed Python files, touched tests) pass, the worktree branch is committed
locally. Lena never pushes or merges it automatically.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

from loguru import logger

from core.config import settings

from .base import BaseSkill, SkillResult, SkillResultStatus

# Lena may never change its own rules, checks, dependency manifest or env files.
PROTECTED = re.compile(
    r"^(?:AGENTS\.md|LICENSE|NOTICE|\.github/.*|scripts/regress\.py"
    r"|backend/skills/self_dev\.py|backend/skills/protection\.py"
    r"|backend/requirements\.txt|.*(?:package-lock\.json|Cargo\.lock)"
    r"|(?:.*/)?\.env(?:\.[^/]+)?)$",
    re.I,
)
_ACTIONS = ("start", "go", "status", "check", "stop")
_ACTIVE = ("awaiting_go", "coding", "failed")
_CHECK_TIMEOUT = 600
_RUFF_TIMEOUT = 300


def _repo() -> Path:
    return Path(settings.BASE_DIR)


def _home() -> Path:
    return Path(settings.DATA_DIR) / "self_dev"


def _job_path() -> Path:
    return _home() / "job.json"


def _load_job() -> dict[str, Any]:
    try:
        data = json.loads(_job_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_job(job: dict[str, Any]) -> None:
    _home().mkdir(parents=True, exist_ok=True)
    _job_path().write_text(json.dumps(job, indent=2), encoding="utf-8")


def _git(*args: str, cwd: Path) -> str:
    try:
        out = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"git {' '.join(args[:2])} failed: {exc}") from exc
    if out.returncode:
        detail = (out.stderr or out.stdout or "").strip()[:300]
        raise RuntimeError(detail or f"git {args[0]} failed ({out.returncode})")
    return out.stdout


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower())[:30].strip("-") or "change"


def _changed(wt: Path) -> list[str]:
    """Tracked changes vs HEAD plus untracked files, repo-relative with '/'."""
    tracked = _git("diff", "--name-only", "-z", "HEAD", cwd=wt)
    untracked = _git("ls-files", "--others", "--exclude-standard", "-z", cwd=wt)
    files = {name.replace("\\", "/") for name in (tracked + untracked).split("\0") if name}
    return sorted(files)


def _tail(text: str, limit: int = 400) -> str:
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return " | ".join(lines[-3:])[:limit]


def _run_check(cmd: list[str], cwd: Path, timeout: int, env: dict[str, str] | None = None):
    try:
        return subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
        )
    except FileNotFoundError:
        return None
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", "timed out")


def _checks(wt: Path) -> tuple[bool, list[str]]:
    """Own gate: protected files, ruff on changed Python, touched tests."""
    changed = _changed(wt)
    notes = [f"Changed: {', '.join(changed) or 'nothing'}."]
    if not changed:
        return False, notes + ["Refused: no changes in the worktree."]
    bad = [f for f in changed if PROTECTED.match(f)]
    if bad:
        return False, notes + [f"Refused: touched protected files {bad}."]
    py = [f for f in changed if f.endswith(".py") and (wt / f).is_file()]
    ok = True
    if py:
        for args, label in (
            (["check"], "ruff check"),
            (["format", "--check"], "ruff format"),
        ):
            done = _run_check([sys.executable, "-m", "ruff", *args, *py], wt, _RUFF_TIMEOUT)
            if done is None:
                notes.append(f"{label}: ruff unavailable")
                continue
            passed = done.returncode == 0
            ok &= passed
            detail = "" if passed else f" ({_tail((done.stdout or '') + ' ' + (done.stderr or ''))})"
            notes.append(f"{label}: {'pass' if passed else 'FAIL'}{detail}")
    tests = [
        f for f in changed
        if f.startswith("backend/tests/") and f.endswith(".py") and (wt / f).is_file()
    ]
    if tests:
        env = {
            **os.environ,
            "PYTHONPATH": str(wt / "backend"),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        done = _run_check(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
             *[f[len("backend/"):] for f in tests]],
            wt / "backend",
            _CHECK_TIMEOUT,
            env=env,
        )
        if done is None:
            notes.append("tests: pytest unavailable")
        else:
            passed = done.returncode == 0
            ok &= passed
            summary = _tail((done.stdout or "") + "\n" + (done.stderr or "")) or "no output"
            notes.append(f"tests: {'pass' if passed else 'FAIL'} ({summary})")
    else:
        notes.append("No test was added or changed.")
    if any(f.startswith("frontend/") for f in changed):
        notes.append("Frontend files changed: not type-checked by self_dev.")
    return bool(ok), notes


class SelfDevSkill(BaseSkill):
    name = "self_dev"
    description = "Change Lena's own code safely: plan, explicit approval, isolated worktree, checks, local commit"

    def get_tools(self):
        return [
            {
                "type": "function",
                "function": {
                    "name": "self_dev",
                    "description": (
                        "Change Lena's own code safely: plan, explicit approval, isolated "
                        "git worktree, checks, local commit."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "action": {
                                "type": "string",
                                "enum": list(_ACTIONS),
                                "description": "start (plan), go (after user says go), status, check, stop.",
                            },
                            "request": {
                                "type": "string",
                                "description": "Feature or fix the user wants in Lena itself.",
                            },
                        },
                        "required": ["action"],
                        "additionalProperties": False,
                    },
                },
            }
        ]

    async def execute(self, tool_name: str, arguments: dict[str, Any]):
        if tool_name != "self_dev":
            return SkillResult(status=SkillResultStatus.ERROR, message=f"Unknown tool: {tool_name}")
        action = str(arguments.get("action") or "").lower()
        try:
            if action == "start":
                return await asyncio.to_thread(self._start, str(arguments.get("request") or ""))
            if action == "go":
                return await self._go()
            if action == "status":
                return await asyncio.to_thread(self._status)
            if action == "check":
                return await asyncio.to_thread(self._check)
            if action == "stop":
                return await asyncio.to_thread(self._stop)
            return SkillResult(
                status=SkillResultStatus.ERROR, message=f"Unknown action: {action or '(none)'}"
            )
        except RuntimeError as exc:
            return SkillResult(status=SkillResultStatus.ERROR, message=f"Self-dev failed: {exc}")
        except Exception:
            logger.exception("Self-dev skill failed")
            return SkillResult(status=SkillResultStatus.ERROR, message="Self-dev action failed.")

    def _start(self, request: str):
        request = request.strip()[:1000]
        if not request:
            return SkillResult(
                status=SkillResultStatus.ERROR,
                message="Describe the change you want in Lena first.",
            )
        job = _load_job()
        if job.get("state") in _ACTIVE:
            return SkillResult(
                status=SkillResultStatus.ERROR,
                message=(
                    "There is already a self-dev job in progress. Check its status, "
                    "finish it, or stop it first."
                ),
            )
        repo = _repo()
        jid = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
        branch = f"lena-self/{_slug(request)}-{jid}"
        wt = _home() / "jobs" / jid
        wt.parent.mkdir(parents=True, exist_ok=True)
        _git("worktree", "add", "-q", "-b", branch, str(wt), "HEAD", cwd=repo)
        job = {
            "id": jid,
            "request": request,
            "dir": str(wt),
            "branch": branch,
            "state": "awaiting_go",
            "at": time.time(),
            "checks": [],
        }
        _save_job(job)
        return SkillResult(
            status=SkillResultStatus.SUCCESS,
            message=(
                f"Created isolated worktree {wt} on branch {branch}. "
                "Inspect the relevant code and present a short plan to the user. "
                "Do NOT edit any files yet. Only after the user explicitly says go, "
                "call self_dev action=go (which also asks for local approval)."
            ),
            data={"id": jid, "dir": str(wt), "branch": branch, "state": "awaiting_go"},
        )

    async def _go(self):
        job = _load_job()
        if job.get("state") != "awaiting_go":
            return SkillResult(
                status=SkillResultStatus.ERROR,
                message="There is no self-dev plan waiting for your go.",
            )
        reason = (
            f"Start coding a change to Lena in an isolated worktree on branch "
            f"{job.get('branch')}: {str(job.get('request', ''))[:120]}"
        )
        from .approval import approve
        from .policy import Decision

        if not await approve(
            self,
            "self_dev",
            {"action": "go", "branch": job.get("branch", ""), "request": job.get("request", "")},
            warning=reason,
            decision=Decision("confirm", reason),
        ):
            return SkillResult(
                status=SkillResultStatus.ERROR,
                message="Local approval was not granted. Nothing was changed.",
            )
        job["state"] = "coding"
        _save_job(job)
        return SkillResult(
            status=SkillResultStatus.SUCCESS,
            message=(
                f"Approved. Edit only inside the worktree at {job['dir']} (use absolute paths) "
                f"on branch {job['branch']}. Do not touch the running copy. Add or update a test "
                "under backend/tests, then call self_dev action=check."
            ),
            data={"dir": job["dir"], "branch": job["branch"], "state": "coding"},
        )

    def _status(self):
        job = _load_job()
        if not job:
            return SkillResult(status=SkillResultStatus.SUCCESS, message="No self-dev job.")
        checks = "; ".join(job.get("checks") or [])
        message = (
            f"Self-dev job {job.get('state')}: {job.get('request', '')}\n"
            f"Branch: {job.get('branch', '')}\nWorktree: {job.get('dir', '')}"
            + (f"\nChecks: {checks}" if checks else "")
        )
        return SkillResult(status=SkillResultStatus.SUCCESS, message=message, data=job)

    def _check(self):
        job = _load_job()
        if not job:
            return SkillResult(status=SkillResultStatus.ERROR, message="No self-dev job.")
        if job.get("state") == "done":
            return SkillResult(
                status=SkillResultStatus.SUCCESS,
                message=f"Already checked and committed on branch {job.get('branch')}.",
            )
        if job.get("state") not in ("coding", "failed"):
            return SkillResult(
                status=SkillResultStatus.ERROR,
                message="The change is not ready for checks; it needs an approved go first.",
            )
        wt = Path(job["dir"])
        if not wt.is_dir():
            return SkillResult(
                status=SkillResultStatus.ERROR,
                message="The self-dev worktree is missing.",
            )
        ok, notes = _checks(wt)
        job["checks"] = notes
        if ok:
            try:
                _git("add", "-A", cwd=wt)
                _git("commit", "-qm", f"self-dev: {job['request'][:60]}", cwd=wt)
            except RuntimeError as exc:
                job["state"] = "failed"
                _save_job(job)
                return SkillResult(
                    status=SkillResultStatus.ERROR,
                    message=f"Checks passed but commit failed: {exc}. Notes: {' '.join(notes)}",
                )
            job["state"] = "done"
            _save_job(job)
            return SkillResult(
                status=SkillResultStatus.SUCCESS,
                message=(
                    f"Checks passed and committed locally on branch {job['branch']}. "
                    f"Nothing was pushed or merged. {' '.join(notes)}"
                ),
                data=job,
            )
        job["state"] = "failed"
        _save_job(job)
        return SkillResult(
            status=SkillResultStatus.ERROR,
            message=(
                f"Checks failed; nothing was committed. {' '.join(notes)} "
                f"Fix inside {wt} and run check again, or stop."
            ),
            data=job,
        )

    def _stop(self):
        job = _load_job()
        if not job:
            return SkillResult(status=SkillResultStatus.ERROR, message="No self-dev job to stop.")
        if job.get("state") == "stopped":
            return SkillResult(status=SkillResultStatus.SUCCESS, message="Self-dev job already stopped.")
        job["state"] = "stopped"
        _save_job(job)
        return SkillResult(
            status=SkillResultStatus.SUCCESS,
            message=(
                f"Stopped. Worktree {job.get('dir')} and branch {job.get('branch')} were left in "
                "place for inspection; nothing was merged or pushed."
            ),
            data={"branch": job.get("branch"), "dir": job.get("dir"), "state": "stopped"},
        )
