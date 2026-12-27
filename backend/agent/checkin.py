"""Proactive check-ins on stale commitments (slice 2 of the agent build).

When Lena has an open commitment from earlier and the user has been away for
a while, she may gently ask about it -- once per cooldown, oldest first.
The scheduling policy (age gates, cooldown, ordering) lives in pure functions
here so tests can exercise it without a bot, a database or an LLM.
The CheckIn class only wires it into a live turn, mirroring agent.background.

Enhanced with ambient context integration for smarter proactive behavior.
"""
import asyncio
import contextvars
import hashlib
import json
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from loguru import logger
from core.config import settings
from core import commitments_db
from resources.monitor import monitor
from rules.store import atomic, writer
from .ambient import AmbientContext, CONTEXT_WINDOW

checkin = contextvars.ContextVar("checkin", default=None)
MAX_SECONDS = 90
PRUNE_SECS = 30 * 86400  # forget mention history older than this


def key(text):
    """Stable identity for a commitment so cooldown survives rewording."""
    norm = re.sub(r"\s+", " ", str(text or "")).strip().lower()
    return hashlib.sha1(norm.encode()).hexdigest()[:16]


def ago(ts, now=None):
    now = time.time() if now is None else now
    delta = max(0.0, now - float(ts or 0))
    if delta >= 86400:
        days = int(delta // 86400)
        return f"{days} day{'s' if days != 1 else ''} ago"
    if delta >= 3600:
        hours = int(delta // 3600)
        return f"{hours} hour{'s' if hours != 1 else ''} ago"
    if delta >= 60:
        return "about an hour ago" if delta >= 1800 else "a few minutes ago"
    return "just now"


def due(items, now=None, min_age_secs=86400, cooldown_secs=86400, mentioned=None, limit=1):
    """Oldest-first commitments old enough and not mentioned recently."""
    now = time.time() if now is None else now
    mentioned = mentioned or {}
    out = []
    for item in items:
        ts = float(item.get("ts") or 0)
        if now - ts < min_age_secs:
            continue
        last = float(mentioned.get(key(item.get("text", ""))) or 0)
        if now - last < cooldown_secs:
            continue
        out.append(item)
    out.sort(key=lambda i: float(i.get("ts") or 0))
    return out[:max(0, limit)]


def instruction_for(item, now=None):
    now = time.time() if now is None else now
    ts = float(item.get("ts") or 0)
    day = datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
    text = re.sub(r"\s+", " ", str(item.get("text", ""))).strip()
    return (
        "PROACTIVE CHECK-IN -- this turn was started by you, not by the user; "
        "the user has been away. An open commitment from "
        f"{day} ({ago(ts, now)}): \"{text}\". "
        "In your own voice, in one or two sentences, ask whether they want to "
        "pick it back up or close it out. Do not add new tasks or invent "
        "details. If it no longer makes sense, gently suggest retiring it."
    )


class CheckIn:
    """Owns the proactive turn. speaker/push stay None until a live surface wires them."""

    def __init__(self, bot, path=None):
        self.bot = bot
        self.path = Path(path) if path else Path(settings.DATA_DIR) / "checkins.json"
        self.lock = threading.Lock()
        self.speaker = None
        self.push = None
        self.task = None
        self.last_fire = 0.0

    def _load(self):
        try:
            data = json.loads(self.path.read_bytes())
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, mentioned):
        with writer(self.path.parent):
            atomic(self.path, json.dumps(mentioned, ensure_ascii=False).encode())

    def record(self, keys):
        with self.lock:
            mentioned = self._load()
            now = time.time()
            for k in keys:
                mentioned[k] = now
            self._save({k: v for k, v in mentioned.items() if now - v < PRUNE_SECS})

    def candidates(self, now=None):
        items = commitments_db.open_items(limit=5)
        return due(
            items,
            now=now,
            min_age_secs=settings.CHECKIN_MIN_AGE_HOURS * 3600,
            cooldown_secs=settings.CHECKIN_COOLDOWN_HOURS * 3600,
            mentioned=self._load(),
            limit=1,
        )

    def ambient_candidates(self, ambient: AmbientContext) -> List[Dict[str, Any]]:
        """
        Generate proactive check-in candidates based on ambient context.
        Returns a list of suggestions that Lena might make based on
        what she's observed around the user.
        """
        candidates = []

        # Get system state from recent snapshots
        with ambient._lock:
            now = time.time()
            recent = [
                s for s in ambient.snapshots
                if now - s.get("timestamp", 0) < CONTEXT_WINDOW
            ]

        if not recent:
            return candidates

        # Check for low RAM
        latest_system = recent[-1].get("system_state", {})
        ram_mb = latest_system.get("ram_available_mib", 999)
        if ram_mb is not None and ram_mb < 1536 and ambient.should_mention("low_ram"):
            candidates.append({
                "type": "ambient",
                "topic": "low_ram",
                "text": f"I noticed your system has less than {int(ram_mb)} MB of RAM available right now. Would you like me to help identify what's using memory?",
                "urgency": "medium",
                "timestamp": now
            })

        # Check for low disk space
        disk_gb = latest_system.get("disk_free_gb", 99)
        if disk_gb is not None and disk_gb < 10 and ambient.should_mention("low_disk"):
            candidates.append({
                "type": "ambient",
                "topic": "low_disk",
                "text": f"Your drive is running low on space with only about {disk_gb:.1f} GB free. Want me to help find files that can be cleaned up?",
                "urgency": "medium",
                "timestamp": now
            })

        # Check for unusual processes
        unusual = latest_system.get("unusual_processes", [])
        if unusual and ambient.should_mention("high_cpu"):
            candidates.append({
                "type": "ambient",
                "topic": "high_cpu",
                "text": f"I noticed some processes are using unusually high CPU: {', '.join(unusual[:3])}. Would you like me to investigate?",
                "urgency": "low",
                "timestamp": now
            })

        # Check for recent file activity that might need follow-up
        recent_files = [s.get("recent_file") for s in recent if s.get("recent_file")]
        unique_files = list(dict.fromkeys(recent_files))[-3:]  # Last 3 unique files
        if unique_files and ambient.should_mention("recent_files"):
            candidates.append({
                "type": "ambient",
                "topic": "recent_files",
                "text": f"I noticed you've been working on {len(unique_files)} different files recently. Is there anything I can help organize or summarize?",
                "urgency": "low",
                "timestamp": now
            })

        # Sort by urgency (medium first, then low)
        candidates.sort(key=lambda x: 0 if x["urgency"] == "medium" else 1)
        return candidates

    def idle(self):
        lock = getattr(self.bot, "_turn_lock", None)
        if lock is not None and lock.locked():
            return False
        if monitor.busy():
            return False
        return time.monotonic() - getattr(self.bot, "last_interaction", time.monotonic()) >= settings.CHECKIN_IDLE_SECS

    async def tick(self, ambient: Optional[AmbientContext] = None):
        from .missions import paused
        if await asyncio.to_thread(paused):
            return
        if self.speaker is None and self.push is None:
            return
        if time.time() - self.last_fire < settings.CHECKIN_GAP_SECS:
            return
        if not self.idle():
            return

        # First try ambient-based proactive opportunities
        if ambient:
            ambient_items = await asyncio.to_thread(self.ambient_candidates, ambient)
            if ambient_items:
                item = ambient_items[0]
                instruction = f"""PROACTIVE AMBIENT CHECK-IN -- this turn was started by you, not by the user; the user has been away.

{item['text']}

Respond in your own voice. If they want help, offer to use your tools. Keep it brief."""
                self.last_fire = time.time()
                from agent.orchestrator import TurnIO
                answer = None
                token = checkin.set(item)
                try:
                    async with asyncio.timeout(MAX_SECONDS):
                        answer = await self.bot.process_stream(instruction, TurnIO(cancel=asyncio.Event()))
                        if self.push:
                            await self.push({"type": "checkin", "id": item.get("topic"),
                                             "text": item.get("text", ""), "reply": answer or ""})
                        if answer and self.speaker:
                            await self.speaker(answer)
                except TimeoutError:
                    if answer is None:
                        from core import turns_db
                        turns_db.add_turn(self.bot.session_id, instruction, "Check-in turn timed out.", [], {})
                finally:
                    checkin.reset(token)
                return

        # Fall back to commitment-based check-ins
        items = await asyncio.to_thread(self.candidates)
        if not items:
            return
        item = items[0]
        instruction = instruction_for(item)
        self.last_fire = time.time()
        from agent.orchestrator import TurnIO
        answer = None
        token = checkin.set(item)
        try:
            async with asyncio.timeout(MAX_SECONDS):
                answer = await self.bot.process_stream(instruction, TurnIO(cancel=asyncio.Event()))
                if self.push:
                    await self.push({"type": "checkin", "id": item.get("id"),
                                     "text": item.get("text", ""), "reply": answer or ""})
                if answer and self.speaker:
                    await self.speaker(answer)
            await asyncio.to_thread(self.record, [key(item.get("text", ""))])
        except TimeoutError:
            if answer is None:
                from core import turns_db
                turns_db.add_turn(self.bot.session_id, instruction, "Check-in turn timed out.", [], {})
        finally:
            checkin.reset(token)

    async def loop(self):
        while True:
            try:
                await self.tick()
            except Exception:
                logger.exception("Check-in unavailable")
                await asyncio.sleep(30)
            await asyncio.sleep(15)

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None
