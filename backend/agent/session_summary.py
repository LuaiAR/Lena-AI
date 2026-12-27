"""Session state summarization for multi-session continuity.

When Lena starts a new session, she can summarize what happened in
previous sessions: open commitments, completed tasks, and context that
helps her continue work unprompted. This is essential for assistant-grade
behavior where the AI remembers where it left off.
"""

import time
from datetime import datetime
from typing import Any, Dict, List, Optional

from core import commitments_db as cb
from core.config import settings
from loguru import logger
from tasks.store import TaskStore


def summarize_open_commitments(limit: int = 5) -> List[Dict[str, Any]]:
    """
    Get a summary of open commitments from previous sessions.

    Returns a list of commitment summaries that Lena can use to remind
    herself (and the user) of pending work.
    """
    try:
        items = cb.open_items(limit=limit)
        result = []
        for item in items:
            ts = float(item.get("ts", 0))
            age_hours = (time.time() - ts) / 3600
            result.append(
                {
                    "id": item.get("id"),
                    "text": item.get("text", ""),
                    "age_hours": round(age_hours, 1),
                    "created_at": datetime.fromtimestamp(ts).isoformat()
                    if ts
                    else None,
                }
            )
        return result
    except Exception as e:
        logger.debug(f"Could not load commitments: {e}")
        return []


def summarize_completed_tasks(limit: int = 5) -> List[Dict[str, Any]]:
    """
    Get a summary of recently completed tasks.

    This helps Lena report back on work that was finished in previous sessions.
    """
    try:
        completed = [
            row
            for row in TaskStore(settings.DATA_DIR).select(status="done")
            if row.get("completed_at")
        ]
        # Sort by completion time, newest first
        completed.sort(key=lambda x: x.get("completed_at", ""), reverse=True)

        result = []
        for task in completed[:limit]:
            result.append(
                {
                    "id": task.get("id"),
                    "title": task.get("title", ""),
                    "goal": task.get("goal", ""),
                    "completed_at": task.get("completed_at"),
                }
            )
        return result
    except Exception as e:
        logger.debug(f"Could not load completed tasks: {e}")
        return []


def generate_session_summary() -> str:
    """
    Generate a comprehensive session summary for Lena to use at startup.

    This is what gets injected into the system prompt when Lena starts
    a new session. It includes:
    - Open commitments from previous sessions
    - Recently completed tasks
    - Context that helps her continue work unprompted

    Returns a formatted string ready for injection into prompts.
    """
    commitments = summarize_open_commitments()
    completed = summarize_completed_tasks()

    parts = []

    # Commitments section
    if commitments:
        open_count = len(commitments)
        oldest_age = max(c["age_hours"] for c in commitments) if commitments else 0

        parts.append(
            f"SESSION SUMMARY: You have {open_count} open commitment{'s' if open_count > 1 else ''} from previous sessions."
        )
        if oldest_age > 24:
            parts.append(
                f"Oldest commitment is {oldest_age / 24:.1f} days old and may need attention."
            )

        for c in commitments[:3]:
            age_str = (
                f"{c['age_hours']:.0f}h ago"
                if c["age_hours"] < 24
                else f"{int(c['age_hours'] / 24)}d ago"
            )
            parts.append(f"  - {c['text']} ({age_str})")

    # Completed tasks section
    if completed:
        parts.append(
            f"You recently completed {len(completed)} task{'s' if len(completed) > 1 else ''}."
        )
        for t in completed[:3]:
            parts.append(f"  - {t['title']}")

    # Combined summary
    if parts:
        return "\n".join(parts)

    return "SESSION SUMMARY: No pending commitments or recent task history found."


def generate_resume_prompt(commitments: List[Dict], completed: List[Dict]) -> str:
    """
    Generate a prompt that helps Lena resume work where she left off.

    This is used when there are specific items to follow up on.
    """
    if not commitments and not completed:
        return None

    parts = []

    if commitments:
        parts.append("You have pending commitments from previous sessions:")
        for c in commitments:
            parts.append(f"  - {c['text']}")

    if completed:
        parts.append("You recently completed tasks that may need follow-up:")
        for t in completed:
            parts.append(f"  - {t['title']}: {t.get('goal', '')}")

    if not parts:
        return None

    prompt = "RESUME CONTEXT -- these items are from your previous session:\n\n"
    prompt += "\n".join(parts)
    prompt += "\n\nIf any of these are still relevant, offer to continue working on them. Otherwise, briefly summarize what you accomplished and ask if there's anything new you can help with."

    return prompt


def create_briefing_message() -> str:
    """
    Create a proactive greeting message for when Lena starts a new session.

    This is the 'speak-first briefing' mentioned in INSTRUCTIONS.md Step 2.
    """
    commitments = summarize_open_commitments()
    completed = summarize_completed_tasks()

    if not commitments and not completed:
        return None

    parts = []

    # Start with greeting
    parts.append("Welcome back!")

    # Mention pending items
    if commitments:
        open_count = len(commitments)
        parts.append(
            f"I see you have {open_count} pending item{'s' if open_count > 1 else ''} from before."
        )

    if completed:
        done_count = len(completed)
        parts.append(
            f"The history shows {done_count} completed task{'s' if done_count > 1 else ''} in recent history."
        )

    # Offer to continue
    if commitments:
        oldest = max(commitments, key=lambda x: x["age_hours"])
        parts.append(f"The oldest is '{oldest['text']}' -- want me to pick that up?")
    elif completed:
        first_done = completed[0]
        parts.append(f"I completed '{first_done['title']}'. Want to see the results?")

    return "\n".join(parts)


def inject_context_into_prompt(base_prompt: str, session_summary: str) -> str:
    """
    Inject session summary into an existing prompt.

    Args:
        base_prompt: The original system prompt
        session_summary: The session summary to inject

    Returns:
        Combined prompt with session summary included
    """
    return f"{base_prompt}\n\n---\n\n{session_summary}"


class SessionSummaryCache:
    """
    Cache for session summaries to avoid repeated database reads.

    Summary is refreshed on each session start and cached for the duration.
    """

    def __init__(self):
        self._cache: Optional[str] = None
        self._cached_at: float = 0
        self._cache_ttl = 300  # 5 minutes

    def get(self) -> str:
        """Get cached summary or regenerate."""
        if self._cache is None or time.time() - self._cached_at > self._cache_ttl:
            self._cache = generate_session_summary()
            self._cached_at = time.time()
        return self._cache

    def refresh(self):
        """Force refresh of the cache."""
        self._cache = generate_session_summary()
        self._cached_at = 0  # Will be set on next get()


# Global cache instance
_session_summary_cache = SessionSummaryCache()


def get_session_summary() -> str:
    """Get the current session summary from cache."""
    return _session_summary_cache.get()


def refresh_session_summary():
    """Refresh the session summary cache."""
    _session_summary_cache.refresh()
