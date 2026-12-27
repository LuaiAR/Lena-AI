"""
Blender skill (p36): headless Blender automation.

Runs Blender scripts and renders via the CLI (``blender --background``),
which never needs a GPU window and is safe to run while Lena is talking.
The GUI can also be opened for the user on demand. All subprocess work
goes through a thread so the asyncio event loop is never blocked.

No new dependencies: the executable is located with the same logic the
installed-apps skill uses (registry / shortcuts / PATH).
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from loguru import logger

from .base import BaseSkill, SkillResult, SkillResultStatus

TAIL_CHARS = 4000          # how much console output we hand back to the model
DEFAULT_TIMEOUT = 180      # seconds for --python scripts
RENDER_TIMEOUT = 600       # seconds for renders


def _find_blender() -> Optional[Path]:
    """Locate blender.exe: registry/shortcuts first (handles the
    Microsoft Store launcher), then PATH."""
    try:
        from .installed_apps import locate
        hit = locate("blender")
        if hit:
            return Path(hit)
    except Exception as e:  # noqa: BLE001 - locate is best-effort
        logger.debug(f"blender: installed_apps lookup failed: {e}")
    on_path = shutil.which("blender")
    return Path(on_path) if on_path else None


def _render_candidates(out: Path, frame: int) -> List[Path]:
    """Blender appends/zero-pads frame numbers to the -o pattern, so the
    exact file name is not always predictable. Return the plausible
    candidates, newest first."""
    parent, suffix = out.parent, out.suffix or ".png"
    base = out.name.split("#")[0]
    if base.endswith(suffix):
        base = base[: -len(suffix)]
    found = list(parent.glob(base + "*" + suffix)) if parent.exists() else []
    exact = [parent / f"{base}{frame:04d}{suffix}", parent / f"{base}{frame}{suffix}"]
    for cand in exact:
        if cand.exists() and cand not in found:
            found.append(cand)
    found.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return found


class BlenderSkill(BaseSkill):
    name = "blender"
    description = "Run Blender scripts headless, render scenes and open Blender for the user"
    version = "0.1.0"

    def __init__(self, finder=_find_blender):
        super().__init__()
        self._finder = finder
        self._exe_cache: Optional[Path] = None

    # -- executable resolution -------------------------------------------

    def _exe(self, refresh: bool = False) -> Optional[Path]:
        if refresh or self._exe_cache is None:
            self._exe_cache = self._finder()
        return self._exe_cache

    def _run(self, args: List[str], timeout: int) -> Tuple[int, str]:
        """Blocking run; callers wrap it in asyncio.to_thread."""
        exe = str(self._exe())
        proc = subprocess.run(
            [exe, *args],
            capture_output=True, text=True,
            encoding="utf-8", errors="replace",
            timeout=timeout,
        )
        out = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
        out = out.strip()
        return proc.returncode, out[-TAIL_CHARS:]

    @staticmethod
    def _tail(out: str) -> str:
        return out[-TAIL_CHARS:]

    # -- tools -------------------------------------------------------------

    def get_tools(self) -> List[Dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": "blender_status",
                    "description": (
                        "Check if Blender is installed; report version and executable path. "
                        "Call before promising Blender work."
                    ),
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "blender_run_script",
                    "description": (
                        "Run a Python script inside headless Blender (--background): create, "
                        "edit, model, rig or animate scenes. Full bpy API."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "script_path": {
                                "type": "string",
                                "description": "Absolute path to the .py script to execute.",
                            },
                            "blend_path": {
                                "type": "string",
                                "description": "Optional .blend file to load first.",
                            },
                            "timeout_seconds": {
                                "type": "integer",
                                "description": "Kill the script after this many seconds (180).",
                            },
                        },
                        "required": ["script_path"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "blender_render",
                    "description": (
                        "Render a frame or whole animation of a .blend headless; returns "
                        "image path(s). Never overwrites existing renders."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "blend_path": {"type": "string", "description": "Absolute path to the .blend file."},
                            "output_path": {
                                "type": "string",
                                "description": (
                                    "Absolute output image path, e.g. C:\\Users\\me\\render.png. "
                                    "Use #### in the name to keep the frame-number placeholder."
                                ),
                            },
                            "animation": {
                                "type": "boolean",
                                "description": "Render the whole animation range, not one frame (false).",
                            },
                            "frame": {"type": "integer", "description": "Frame number for single-frame renders (1)."},
                            "timeout_seconds": {"type": "integer", "description": "Kill the render after this many seconds (600)."},
                        },
                        "required": ["blend_path", "output_path"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "blender_open",
                    "description": (
                        "Open the Blender GUI, optionally loading a .blend file. "
                        "Returns immediately."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "blend_path": {"type": "string", "description": "Optional .blend file to open."},
                        },
                        "required": [],
                    },
                },
            },
        ]

    # -- execute -----------------------------------------------------------

    async def execute(self, tool_name: str, arguments: Dict[str, Any]) -> SkillResult:
        handler = {
            "blender_status": self._status,
            "blender_run_script": self._run_script,
            "blender_render": self._render,
            "blender_open": self._open,
        }.get(tool_name)
        if handler is None:
            return SkillResult(status=SkillResultStatus.ERROR, message=f"Unknown tool {tool_name}")
        return await handler(arguments or {})

    async def _status(self, args: Dict[str, Any]) -> SkillResult:
        exe = await asyncio.to_thread(self._exe, True)
        if not exe:
            return SkillResult(
                status=SkillResultStatus.SUCCESS,
                message=("Blender is not installed (or not on PATH). I can still write the "
                         "bpy scripts, but cannot execute them until Blender is installed."),
                data={"installed": False},
            )
        rc, out = await asyncio.to_thread(self._run, ["--version"], 30)
        version = out.splitlines()[0] if out else "unknown"
        return SkillResult(
            status=SkillResultStatus.SUCCESS,
            message=f"Blender is installed: {version} at {exe}",
            data={"installed": True, "path": str(exe), "version": version, "rc": rc},
        )

    def _check_file(self, raw: str, what: str, suffix: Optional[str]) -> Tuple[Optional[Path], Optional[SkillResult]]:
        if not raw or not str(raw).strip():
            return None, SkillResult(status=SkillResultStatus.ERROR, message=f"{what} is required.")
        p = Path(str(raw).strip().strip('"'))
        if not p.is_absolute():
            p = Path.cwd() / p
        if not p.is_file():
            return None, SkillResult(
                status=SkillResultStatus.ERROR,
                message=f"{what} not found: {p}. Write the file first (write_code_file) and retry.",
            )
        if suffix and p.suffix.lower() != suffix:
            return None, SkillResult(
                status=SkillResultStatus.ERROR,
                message=f"{what} must be a {suffix} file, got {p.name}.",
            )
        return p, None

    async def _run_script(self, args: Dict[str, Any]) -> SkillResult:
        exe = self._exe()
        if not exe:
            return SkillResult(
                status=SkillResultStatus.ERROR,
                message="Blender is not installed on this machine. I can still author the bpy script for the user.",
            )
        script, err = self._check_file(args.get("script_path"), "script_path", ".py")
        if err:
            return err
        cli = ["--background", "--python", str(script)]
        blend = args.get("blend_path") or ""
        if blend:
            blend_p, err = self._check_file(blend, "blend_path", ".blend")
            if err:
                return err
            cli = ["--background", str(blend_p), "--python", str(script)]
        timeout = int(args.get("timeout_seconds") or DEFAULT_TIMEOUT)
        try:
            rc, out = await asyncio.to_thread(self._run, cli, timeout)
        except subprocess.TimeoutExpired:
            return SkillResult(
                status=SkillResultStatus.ERROR,
                message=f"Script killed after {timeout}s timeout: {script}",
            )
        if rc != 0:
            return SkillResult(
                status=SkillResultStatus.ERROR,
                message=f"Blender script failed (exit {rc}). Console tail:\n{self._tail(out)}",
                data={"rc": rc, "output": self._tail(out)},
            )
        return SkillResult(
            status=SkillResultStatus.SUCCESS,
            message=f"Script finished (exit 0). Console tail:\n{self._tail(out) or '(no output)'}",
            data={"rc": 0, "output": self._tail(out)},
        )

    async def _render(self, args: Dict[str, Any]) -> SkillResult:
        exe = self._exe()
        if not exe:
            return SkillResult(
                status=SkillResultStatus.ERROR,
                message="Blender is not installed on this machine; rendering is not possible yet.",
            )
        blend, err = self._check_file(args.get("blend_path"), "blend_path", ".blend")
        if err:
            return err
        out_raw = str(args.get("output_path") or "").strip().strip('"')
        if not out_raw:
            return SkillResult(status=SkillResultStatus.ERROR, message="output_path is required.")
        out = Path(out_raw)
        if not out.is_absolute():
            out = Path.cwd() / out
        out.parent.mkdir(parents=True, exist_ok=True)

        # Never overwrite: shift an existing render aside with a timestamp.
        if "#" not in out.name and out.exists():
            stamp = time.strftime("%Y%m%d-%H%M%S")
            out = out.with_name(f"{out.stem}_{stamp}{out.suffix or '.png'}")

        animation = bool(args.get("animation"))
        frame = int(args.get("frame") or 1)
        cli = ["--background", str(blend), "--render-output", str(out), "--render-format", "PNG"]
        cli += ["-a"] if animation else ["-f", str(frame)]
        timeout = int(args.get("timeout_seconds") or RENDER_TIMEOUT)
        try:
            rc, out_txt = await asyncio.to_thread(self._run, cli, timeout)
        except subprocess.TimeoutExpired:
            return SkillResult(
                status=SkillResultStatus.ERROR,
                message=f"Render killed after {timeout}s timeout: {blend}",
            )
        rendered = _render_candidates(out, frame) if animation else [
            c for c in _render_candidates(out, frame) if c.is_file() and c.stat().st_size > 0
        ]
        if rc != 0 or not rendered:
            tail = self._tail(out_txt)
            return SkillResult(
                status=SkillResultStatus.ERROR,
                message=f"Render failed (exit {rc}, no output file). Console tail:\n{tail}",
                data={"rc": rc, "output": tail},
            )
        paths = [str(p) for p in rendered] if animation else [str(rendered[0])]
        first = rendered[0] if len(rendered) == 1 else rendered[0]
        msg = (f"Rendered {len(rendered)} frame(s) to {first}"
               if len(rendered) > 1 else f"Rendered to {rendered[0]}")
        return SkillResult(
            status=SkillResultStatus.SUCCESS,
            message=msg + ". You can show it to the user by opening it or describing it.",
            data={"rc": 0, "files": paths, "output": self._tail(out_txt)},
        )

    async def _open(self, args: Dict[str, Any]) -> SkillResult:
        exe = self._exe()
        if not exe:
            return SkillResult(
                status=SkillResultStatus.ERROR,
                message="Blender is not installed on this machine.",
            )
        blend_arg: List[str] = []
        blend = args.get("blend_path") or ""
        if blend:
            p, err = self._check_file(blend, "blend_path", ".blend")
            if err:
                return err
            blend_arg = [str(p)]
        kwargs: Dict[str, Any] = {}
        if os.name == "nt":
            # Own console window; do not block us.
            kwargs["creationflags"] = 0x00000010 | 0x00000200  # NEW_CONSOLE | DETACHED
        try:
            proc = await asyncio.to_thread(
                subprocess.Popen, [str(exe), *blend_arg], **kwargs)
        except OSError as e:
            return SkillResult(status=SkillResultStatus.ERROR, message=f"Could not start Blender: {e}")
        return SkillResult(
            status=SkillResultStatus.SUCCESS,
            message=f"Blender launched (pid {proc.pid}). The user can work in it now.",
            data={"pid": proc.pid},
        )
