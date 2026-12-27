"""Follow-through verification for autonomous completion checks.

After Lena takes actions (especially destructive or multi-step ones), she
should verify they completed successfully and report back unprompted. This
enables true assistant behavior where work continues without user prompting.

This module tracks pending verifications and schedules follow-up checks.
"""

import asyncio
import json
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional

from core.config import settings
from loguru import logger
from rules.store import atomic, writer

# Verification items that need follow-up
VERIFICATION_PATH = Path(settings.DATA_DIR) / "verifications.json"


@dataclass
class FollowUpTask:
    """A task that needs verification after completion."""

    id: str
    action_type: str  # e.g., "delete_files", "move_files", "create_task"
    target_description: str  # Human-readable description
    timestamp: float
    status: str = "pending"  # pending, verified, failed, cancelled
    result: Optional[str] = None
    max_wait_seconds: int = 300  # 5 minutes default
    callback: Optional[Callable] = None


class FollowThrough:
    """
    Manages follow-up verification tasks after Lena takes actions.

    When Lena completes a multi-step or destructive action, she should
    create a verification task. After the appropriate wait period,
    she automatically checks if the action succeeded and reports back.
    """

    def __init__(self):
        self.tasks: Dict[str, FollowUpTask] = {}
        self._lock = threading.RLock()
        self._path = VERIFICATION_PATH
        self._running = False
        self._task: Optional[asyncio.Task] = None
        self._load()

    def _load(self):
        """Load pending verifications from disk."""
        try:
            if self._path.exists():
                data = json.loads(self._path.read_bytes())
                if isinstance(data, list):
                    for item in data:
                        task = FollowUpTask(
                            id=item.get("id", ""),
                            action_type=item.get("action_type", ""),
                            target_description=item.get("target_description", ""),
                            timestamp=item.get("timestamp", 0),
                            status=item.get("status", "pending"),
                            result=item.get("result"),
                            max_wait_seconds=item.get("max_wait_seconds", 300),
                        )
                        self.tasks[task.id] = task
        except Exception as e:
            logger.debug(f"Could not load verifications: {e}")

    def _save(self):
        """Save pending verifications to disk."""
        with writer(self._path.parent):
            data = [
                {
                    "id": t.id,
                    "action_type": t.action_type,
                    "target_description": t.target_description,
                    "timestamp": t.timestamp,
                    "status": t.status,
                    "result": t.result,
                    "max_wait_seconds": t.max_wait_seconds,
                }
                for t in self.tasks.values()
            ]
            atomic(self._path, json.dumps(data, ensure_ascii=False).encode())

    def schedule(
        self,
        action_type: str,
        target_description: str,
        max_wait_seconds: int = 300,
        callback: Optional[Callable] = None,
    ) -> str:
        """
        Schedule a follow-up verification for an action Lena just took.

        Args:
            action_type: Category of action (e.g., "delete_files", "move_files")
            target_description: Human-readable description of what was done
            max_wait_seconds: How long to wait before verifying
            callback: Optional callback when verification completes

        Returns:
            Task ID for tracking
        """
        task_id = f"vf_{uuid.uuid4().hex}"
        task = FollowUpTask(
            id=task_id,
            action_type=action_type,
            target_description=target_description,
            timestamp=time.time(),
            max_wait_seconds=max_wait_seconds,
            callback=callback,
        )
        with self._lock:
            self.tasks[task_id] = task
            self._save()
        logger.info(f"FollowThrough: scheduled verification for {action_type}")
        return task_id

    def cancel(self, task_id: str) -> bool:
        """Cancel a pending verification."""
        with self._lock:
            if task_id in self.tasks:
                self.tasks[task_id].status = "cancelled"
                self._save()
                return True
        return False

    def get_due(self) -> List[FollowUpTask]:
        """Get verifications that are due for checking."""
        now = time.time()
        with self._lock:
            due = []
            for task in self.tasks.values():
                if task.status != "pending":
                    continue
                if now - task.timestamp >= task.max_wait_seconds:
                    due.append(task)
            return due

    def verify(self, task_id: str, success: bool, result_message: str):
        """
        Manually mark a verification as complete.

        Args:
            task_id: The task ID to mark
            success: Whether the action succeeded
            result_message: Description of the verification result
        """
        with self._lock:
            if task_id in self.tasks:
                self.tasks[task_id].status = "verified" if success else "failed"
                self.tasks[task_id].result = result_message
                self._save()

    def generate_follow_up_prompt(self, task: FollowUpTask) -> str:
        """
        Generate a prompt for Lena to verify the action.
        This is what gets sent to the LLM when it's time to follow up.
        """
        age_minutes = int((time.time() - task.timestamp) / 60)
        return f"""FOLLOW-UP VERIFICATION -- this turn was started by you, not by the user.

You scheduled a verification for an action you took earlier:

Action type: {task.action_type}
Target: {task.target_description}
Time ago: {age_minutes} minutes

Please verify that the action completed successfully. If it did, report back to the user with a brief summary. If it failed or something seems wrong, explain what happened and offer to fix it.

Use your tools to check the current state of whatever you modified."""

    def inspect_due(self):
        from tasks.store import TaskStore

        from .session_summary import refresh_session_summary

        due = self.get_due()
        if not due:
            return []
        store = TaskStore(settings.DATA_DIR)
        if store.corrupt:
            raise ValueError("Task storage unavailable")
        rows = {r["id"]: r for r in store.rows}
        results = []
        for task in due:
            row = rows.get(task.target_description)
            ok = bool(
                row
                and (
                    task.action_type == "create_task"
                    or (
                        task.action_type == "complete_task"
                        and row["status"] == "done"
                        and row["completed_at"]
                    )
                )
            )
            with self._lock:
                if task.status != "pending":
                    continue
                self.verify(
                    task.id,
                    ok,
                    "Confirmed in task store"
                    if ok
                    else "Could not verify. Check task history.",
                )
            results.append(ok)
        refresh_session_summary()
        return results

    async def start_monitor_loop(self):
        from bridge.server import bridge

        self._running = True
        while self._running:
            try:
                results = await asyncio.to_thread(self.inspect_due)
                if results:
                    await bridge.broadcast(
                        {
                            "type": "voice_notice",
                            "message": f"Task checks complete. {sum(results)} confirmed, {results.count(False)} need review.",
                        }
                    )
            except Exception as exc:
                logger.warning(
                    "Follow-through check unavailable ({})", type(exc).__name__
                )
            await asyncio.sleep(30)

    async def stop(self):
        """Stop the monitor loop."""
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await asyncio.gather(self._task, return_exceptions=True)
            except Exception as exc:
                logger.debug(
                    "FollowThrough task cleanup skipped: {}", type(exc).__name__
                )
        logger.info("FollowThrough: stopped")


# Global instance for use across the codebase
_follow_through_instance: Optional[FollowThrough] = None


def get_follow_through() -> FollowThrough:
    """Get or create the global follow-through instance."""
    global _follow_through_instance
    if _follow_through_instance is None:
        _follow_through_instance = FollowThrough()
    return _follow_through_instance
