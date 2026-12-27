import os
import webbrowser
from datetime import datetime
from pathlib import Path
import asyncio
from typing import Any, Dict, List
import pyautogui
import pyperclip
from loguru import logger
from .base import BaseSkill, SkillResult, SkillResultStatus

pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.15

class DesktopSkill(BaseSkill):
    name = "desktop"
    description = "Control Windows apps, windows, mouse, keyboard, clipboard, media and screenshots"
    version = "0.1.0"

    def get_tools(self) -> List[Dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": "open_app_or_url",
                    "description": "Open a Windows application by name/path (e.g. 'notepad', 'calc', 'chrome', 'spotify', 'code') or open a website URL in the default browser.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "target": {"type": "string", "description": "App name, executable path, or https:// URL"}
                        },
                        "required": ["target"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "media_or_volume",
                    "description": "Control system volume or media playback.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "action": {
                                "type": "string",
                                "enum": ["volume_up", "volume_down", "mute", "play_pause", "next_track", "prev_track"],
                            },
                            "steps": {"type": "integer", "default": 5, "description": "Number of volume steps (1-20)"},
                        },
                        "required": ["action"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "clipboard_action",
                    "description": "Read current text from the Windows clipboard or copy new text to it.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "mode": {"type": "string", "enum": ["read", "write"]},
                            "text": {"type": "string", "description": "Text to copy when mode is 'write'"},
                        },
                        "required": ["mode"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "take_screenshot",
                    "description": "Capture a screenshot of the screen and save it to Desktop or Pictures.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "filename": {"type": "string", "description": "Optional filename (e.g. 'capture.png')"}
                        },
                        "required": [],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "press_hotkey",
                    "description": "Press a keyboard shortcut such as ['ctrl', 'c'], ['alt', 'tab'], or ['win', 'd'].",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "keys": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "List of keys to press together",
                            }
                        },
                        "required": ["keys"],
                    },
                },
            },
        ] + self._interaction_tools()

    def _interaction_tools(self):
        def spec(name, description, properties, required=()):
            return {"type": "function", "function": {"name": name, "description": description,
                "parameters": {"type": "object", "properties": properties,
                               "required": list(required), "additionalProperties": False}}}
        integer = {"type": "integer"}
        string = {"type": "string"}
        return [
            spec("list_windows", "List visible Windows window titles and handles; inspect before selecting a target.", {}),
            spec("focus_window", "Activate a visible window by its handle from list_windows.", {"handle": integer}, ["handle"]),
            spec("desktop_geometry", "Get primary screen size, pointer position and active window.", {}),
            spec("mouse_click", "Click a verified primary-screen coordinate. Inspect screen first; verify outcome afterwards.",
                 {"x": integer, "y": integer, "button": {"type": "string", "enum": ["left", "right", "middle"]}, "clicks": integer, "handle": integer}, ["x", "y", "handle"]),
            spec("mouse_move", "Move the pointer to a primary-screen coordinate.", {"x": integer, "y": integer}, ["x", "y"]),
            spec("type_text", "Paste Unicode text into the currently focused field in the specified active window. Does not submit.", {"text": string, "handle": integer}, ["text", "handle"]),
            spec("mouse_scroll", "Scroll in the specified active window; positive is up, negative is down.", {"amount": integer, "handle": integer}, ["amount", "handle"]),
        ]

    def _active_handle(self):
        import ctypes
        return int(ctypes.windll.user32.GetForegroundWindow())

    def _require_active(self, handle):
        from .desktop_uia import guard_owner
        guard_owner(handle)
        if not handle or self._active_handle() != handle:
            raise ValueError("Target window is no longer active; inspect and focus it again.")

    def _coordinate(self, x, y):
        if not pyautogui.onScreen(x, y):
            raise ValueError("Coordinate outside primary screen.")

    def _interaction(self, name, args):
        import time
        data = None
        if name == "list_windows":
            data = [{"handle": int(w._hWnd), "title": w.title} for w in pyautogui.getAllWindows() if w.title][:80]
        elif name == "desktop_geometry":
            data = {"size": list(pyautogui.size()), "pointer": list(pyautogui.position()), "active_handle": self._active_handle()}
        elif name == "focus_window":
            windows = [w for w in pyautogui.getAllWindows() if int(w._hWnd) == args["handle"] and w.title]
            if len(windows) != 1:
                raise ValueError("Window is unavailable.")
            if windows[0].isMinimized:
                windows[0].restore()
            windows[0].activate()
            time.sleep(0.2)
            self._require_active(args["handle"])
        elif name in ("mouse_click", "mouse_move"):
            x, y = args["x"], args["y"]
            self._coordinate(x, y)
            if name == "mouse_click":
                self._require_active(args["handle"])
                clicks = args.get("clicks", 1)
                if clicks not in (1, 2):
                    raise ValueError("Only single and double clicks are supported.")
                pyautogui.click(x, y, clicks=clicks, interval=0.15, button=args.get("button", "left"))
            else:
                pyautogui.moveTo(x, y, duration=0.2)
        elif name == "type_text":
            self._require_active(args["handle"])
            text = args["text"]
            if not text or len(text) > 8000:
                raise ValueError("Text must contain 1–8000 characters.")
            previous = pyperclip.paste()
            try:
                pyperclip.copy(text)
                self._require_active(args["handle"])
                pyautogui.hotkey("ctrl", "v")
                time.sleep(0.35)
            finally:
                pyperclip.copy(previous)
        elif name == "mouse_scroll":
            self._require_active(args["handle"])
            amount = args["amount"]
            if not -20 <= amount <= 20 or amount == 0:
                raise ValueError("Scroll amount must be between -20 and 20, excluding zero.")
            pyautogui.scroll(amount)
        else:
            raise ValueError("Unknown interaction")
        return SkillResult(status=SkillResultStatus.SUCCESS, message=f"{name}: input sent or observation collected; verify UI outcome separately.", data=data)

    async def execute(self, tool_name: str, arguments: Dict[str, Any]) -> SkillResult:
        return await asyncio.to_thread(self._execute, tool_name, arguments)

    def _execute(self, tool_name: str, arguments: Dict[str, Any]) -> SkillResult:
        try:
            if tool_name == "open_app_or_url":
                return self._open_target(arguments["target"])
            elif tool_name == "media_or_volume":
                return self._media_or_volume(arguments["action"], arguments.get("steps", 5))
            elif tool_name == "clipboard_action":
                return self._clipboard(arguments["mode"], arguments.get("text", ""))
            elif tool_name == "take_screenshot":
                return self._screenshot(arguments.get("filename"))
            elif tool_name == "press_hotkey":
                return self._hotkey(arguments["keys"])
            if tool_name in {t["function"]["name"] for t in self._interaction_tools()}:
                return self._interaction(tool_name, arguments)
            return SkillResult(status=SkillResultStatus.ERROR, message=f"Unknown tool: {tool_name}")
        except Exception as e:
            logger.exception(f"DesktopSkill error in {tool_name}")
            return SkillResult(status=SkillResultStatus.ERROR, message=str(e))

    def _open_target(self, target: str) -> SkillResult:
        from .installed_apps import locate
        t = target.strip()
        if t.casefold().startswith("resolve:"):
            path = locate(t.split(":", 1)[1])
            if not path:
                raise ValueError("Application not found. Supply its executable path.")
            return SkillResult(status=SkillResultStatus.SUCCESS, message="Found executable", data={"path": path})
        if t.startswith(("http://", "https://", "www.")):
            url = t if t.startswith("http") else f"https://{t}"
            if not webbrowser.open(url):
                raise RuntimeError("Browser did not accept URL")
            return SkillResult(status=SkillResultStatus.SUCCESS, message=f"Opened URL: {url}")
        try:
            t = locate(t) or t
            os.startfile(t)
        except OSError:
            raise ValueError("Application not found. Use resolve:Name to check installed apps.")
        return SkillResult(status=SkillResultStatus.SUCCESS, message=f"Launched: {t}")

    def _media_or_volume(self, action: str, steps: int = 5) -> SkillResult:
        key_map = {
            "volume_up": "volumeup",
            "volume_down": "volumedown",
            "mute": "volumemute",
            "play_pause": "playpause",
            "next_track": "nexttrack",
            "prev_track": "prevtrack",
        }
        key = key_map[action]
        repeats = max(1, min(steps, 20)) if action in ("volume_up", "volume_down") else 1
        for _ in range(repeats):
            pyautogui.press(key)
        return SkillResult(status=SkillResultStatus.SUCCESS, message=f"Executed {action}")

    def _clipboard(self, mode: str, text: str = "") -> SkillResult:
        if mode == "read":
            content = pyperclip.paste()
            return SkillResult(
                status=SkillResultStatus.SUCCESS,
                message=f"Read {len(content)} chars from clipboard",
                data={"text": content[:4000]},
            )
        pyperclip.copy(text)
        return SkillResult(status=SkillResultStatus.SUCCESS, message=f"Copied {len(text)} chars to clipboard")

    def _screenshot(self, filename: str | None = None) -> SkillResult:
        desktop = Path.home() / "Desktop"
        out_dir = desktop if desktop.exists() else Path.home()
        name = filename or f"lena_screenshot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
        if not name.lower().endswith(".png"):
            name += ".png"
        if Path(name).name != name or any(c in name for c in ("/", "\\", ":")):
            raise ValueError("Screenshot filename must be a basename.")
        out_path = out_dir / name
        from .protection import check_edit
        check_edit(out_path)
        if out_path.exists():
            raise FileExistsError("Screenshot already exists; choose another filename.")
        img = pyautogui.screenshot()
        img.save(str(out_path))
        return SkillResult(status=SkillResultStatus.SUCCESS, message=f"Saved screenshot to {out_path}", data={"path": str(out_path)})

    def _hotkey(self, keys: List[str]) -> SkillResult:
        cleaned = [k.strip().lower() for k in keys if k.strip()]
        if not cleaned:
            return SkillResult(status=SkillResultStatus.ERROR, message="No keys provided")
        from .desktop_uia import guard_owner
        guard_owner(None)
        if any(k in {"enter","return"} for k in cleaned):
            raise ValueError("Use desktop_keys with a named application and explicit approval to submit.")
        pyautogui.hotkey(*cleaned)
        return SkillResult(status=SkillResultStatus.SUCCESS, message=f"Pressed hotkey: {'+'.join(cleaned)}")
