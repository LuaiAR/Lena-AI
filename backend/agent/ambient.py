"""Ambient context watcher for proactive behavior.

Monitors window titles, recent files, calendar events, and system state to
provide Lena with awareness of what's happening around her. This enables
proactive suggestions and contextual responses without explicit user prompts.

Designed to run as a background task that periodically snapshots ambient data
into a ring buffer, which gets injected into prompts when relevant.
"""

import asyncio
import os
import re
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional

import psutil
from core.config import settings
from loguru import logger

# Ring buffer size - keeps last 50 snapshots
RING_BUFFER_SIZE = 50
SNAPSHOT_INTERVAL = 30  # seconds between ambient snapshots
CONTEXT_WINDOW = 180  # seconds - how far back context is relevant


class AmbientContext:
    """Background monitor that collects ambient data for proactive suggestions."""

    def __init__(self):
        self.snapshots: Deque[Dict[str, Any]] = deque(maxlen=RING_BUFFER_SIZE)
        self._lock = threading.RLock()
        self._running = False
        self._task: Optional[asyncio.Task] = None
        self._last_mention: Dict[str, float] = {}  # key -> last mention timestamp
        self._mention_cooldown = 300  # 5 minutes between mentions of same topic

    def start(self):
        """Start the ambient monitoring loop."""
        if self._running:
            return
        self._running = True
        logger.info("AmbientContext: starting background monitor")

    def stop(self):
        """Stop the ambient monitoring loop."""
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                asyncio.get_event_loop().run_until_complete(self._task)
            except Exception as exc:
                logger.debug(
                    "AmbientContext task cleanup skipped: {}", type(exc).__name__
                )
        logger.info("AmbientContext: stopped")

    def get_context_for_prompt(self) -> Optional[str]:
        """
        Generate ambient context block for injection into system prompt.
        Returns None if nothing relevant is available, otherwise returns
        a formatted string with recent observations.
        """
        with self._lock:
            now = time.time()
            recent = [
                s
                for s in self.snapshots
                if now - s.get("timestamp", 0) < CONTEXT_WINDOW
            ]

            if not recent:
                return None

            # Group observations by type
            windows = []
            files = []
            system_events = []

            for snap in reversed(recent):
                if "window_title" in snap and snap.get("window_changed"):
                    windows.append(snap["window_title"])
                if snap.get("recent_file"):
                    files.append(snap["recent_file"])
                if "system_event" in snap:
                    system_events.append(snap["system_event"])

            # Deduplicate
            windows = list(dict.fromkeys(windows))[:5]
            files = list(dict.fromkeys(files))[:5]
            system_events = list(dict.fromkeys(system_events))[:3]

            parts = []

            if windows:
                parts.append(f"Recent window activity: {', '.join(windows)}")

            if files:
                parts.append(f"Recent file types: {', '.join(files[-3:])}")

            if system_events:
                parts.append(f"System events: {', '.join(system_events)}")

            return "AMBIENT CONTEXT:\n" + "\n".join(parts) if parts else None

    def should_mention(self, topic_key: str) -> bool:
        """
        Check if Lena should proactively mention this topic.
        Respects cooldown to avoid spamming the user.
        """
        now = time.time()
        last = self._last_mention.get(topic_key, 0)
        if now - last >= self._mention_cooldown:
            self._last_mention[topic_key] = now
            return True
        return False

    def reset_mentions(self):
        """Reset mention tracking (useful at session start)."""
        with self._lock:
            self._last_mention.clear()


def get_current_window_title() -> Optional[str]:
    """Get the title of the currently active window."""
    try:
        if sys.platform == "win32":
            import ctypes

            user32 = ctypes.windll.user32
            hwnd = user32.GetForegroundWindow()
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buffer = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buffer, length + 1)
                return buffer.value.strip()
    except Exception as e:
        logger.debug(f"Could not get window title: {e}")
    return None


def get_recent_files(directory: Optional[str] = None, count: int = 5) -> List[str]:
    """
    Get recently modified/accessed files.
    Falls back to Windows Recent folder if no directory specified.
    """
    recent = []

    # Try Windows Recent folder first
    if directory is None:
        try:
            shell_folder = os.path.expandvars("%APPDATA%\\Microsoft\\Windows\\Recent")
            for item in Path(shell_folder).iterdir():
                if (
                    item.suffix and item.stat().st_mtime > time.time() - 86400 * 7
                ):  # Last week
                    recent.append(str(item))
        except OSError as exc:
            logger.debug("Recent folder scan skipped: {}", type(exc).__name__)

    # Also check common user directories
    user_dirs = (
        [str(directory)]
        if directory is not None
        else ["%USERPROFILE%\\Downloads", "%USERPROFILE%\\Desktop"]
    )
    for dir_pattern in user_dirs:
        try:
            dir_path = Path(os.path.expandvars(dir_pattern))
            if dir_path.exists():
                for item in dir_path.iterdir():
                    if (
                        item.is_file()
                        and item.stat().st_mtime > time.time() - 86400 * 3
                    ):  # Last 3 days
                        recent.append(str(item))
        except OSError as exc:
            logger.debug("Recent folder scan skipped: {}", type(exc).__name__)

    def modified(name):
        try:
            return Path(name).stat().st_mtime
        except OSError:
            return 0

    return sorted(set(recent), key=modified, reverse=True)[:count]


def get_system_state_snapshot() -> Dict[str, Any]:
    """
    Get current system state for anomaly detection.
    Returns CPU, RAM, disk usage and any unusual processes.
    """
    result = {
        "cpu_percent": 0,
        "ram_available_mib": None,
        "disk_free_gb": None,
        "unusual_processes": [],
        "timestamp": time.time(),
    }

    try:
        # CPU
        result["cpu_percent"] = psutil.cpu_percent(interval=0.1)

        # RAM
        mem = psutil.virtual_memory()
        result["ram_available_mib"] = mem.available / (1024 * 1024)

        # Disk
        disk = psutil.disk_usage(str(settings.BASE_DIR.anchor))
        result["disk_free_gb"] = disk.free / (1024 * 1024 * 1024)

        # NOTE: no per-process enumeration here. psutil.process_iter() on
        # Windows is both slow and unbounded (it froze the ambient loop and
        # the tests). System-level CPU/RAM/disk are sufficient for the
        # anomaly alerts Lena's check-in loop consumes.

    except Exception as e:
        logger.debug(f"System state snapshot error: {e}")

    return result


def active_application():
    # Keep document titles, chats and URLs out of context.
    if sys.platform != "win32":
        return ""
    try:
        import ctypes

        pid = ctypes.c_ulong()
        lib = ctypes.windll.user32
        lib.GetWindowThreadProcessId(lib.GetForegroundWindow(), ctypes.byref(pid))
        return re.sub(r"[^\w. -]", "", psutil.Process(pid.value).name())[:60]
    except (OSError, psutil.Error, ValueError):
        return ""


def ambient_snapshot() -> Dict[str, Any]:
    """
    Create a single ambient context snapshot.
    Returns a dict with all collected ambient data.
    """
    return {
        "timestamp": time.time(),
        "window_title": active_application(),
        "recent_file": (lambda _rf: Path(_rf[0]).suffix[:12] if _rf else None)(
            get_recent_files(count=1)
        ),
        "system_state": get_system_state_snapshot(),
    }


async def ambient_monitor_loop(ambient: AmbientContext):
    """
    Background loop that collects ambient snapshots.
    Runs indefinitely until ambient.stop() is called.
    """
    while ambient._running:
        try:
            from .missions import ambient_enabled, paused

            if await asyncio.to_thread(ambient_enabled) and not await asyncio.to_thread(
                paused
            ):
                snapshot = await asyncio.to_thread(ambient_snapshot)
                with ambient._lock:
                    snapshot["window_changed"] = bool(
                        snapshot["window_title"]
                        and (
                            not ambient.snapshots
                            or ambient.snapshots[-1].get("window_title")
                            != snapshot["window_title"]
                        )
                    )
                    ambient.snapshots.append(snapshot)
                events = check_proactive_opportunities(snapshot, ambient)
                if events:
                    from bridge.server import bridge

                    await bridge.broadcast(
                        {"type": "voice_notice", "message": " ".join(events)}
                    )
            else:
                with ambient._lock:
                    ambient.snapshots.clear()
        except Exception as e:
            logger.debug(f"Ambient monitor error: {e}")

        await asyncio.sleep(SNAPSHOT_INTERVAL)


def check_proactive_opportunities(snapshot: Dict[str, Any], ambient: AmbientContext):
    """
    Check if the current snapshot suggests a proactive suggestion.
    If so, queue it for the next turn.
    """
    system = snapshot.get("system_state", {})
    events = []
    for key, limit, msg in (
        ("ram_available_mib", 1536, "Low available memory."),
        ("disk_free_gb", 10, "Less than 10 GB of disk space remains."),
    ):
        value = system.get(key)
        if value is not None and value < limit and ambient.should_mention(key):
            events.append(msg)
    if events:
        snapshot["system_event"] = " ".join(events)
    return events
