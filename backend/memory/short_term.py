from typing import List, Dict, Any, Optional
from collections import deque
from core.config import settings
from core.text import strip_think
from loguru import logger
from resources.context import SessionFacts


class ShortTermMemory:
    """In-conversation memory (recent messages)."""

    def __init__(self, max_messages: int = None):
        self.max_messages = max_messages or settings.SHORT_TERM_MAX_MESSAGES
        self.facts = SessionFacts()
        self.summary = ""
        self.on_evict = self.on_clear = None
        self.messages: deque = deque(maxlen=self.max_messages)

    def add(self, role: str, content: str, metadata: Optional[Dict] = None) -> None:
        if role == "assistant":
            content = strip_think(content)
        msg = {
            "role": role,
            "content": content,
        }
        if metadata:
            msg["metadata"] = metadata
        if role == "user":
            self.facts.observe(content)
        if len(self.messages) == self.max_messages and self.on_evict:
            self.on_evict(self.messages[0])
        self.messages.append(msg)
        logger.debug(f"Short-term memory: added {role} message")

    def get_messages(self) -> List[Dict[str, Any]]:
        return list(self.messages)

    def get_openai_messages(self) -> List[Dict[str, str]]:
        """Return messages in OpenAI/Ollama chat format."""
        return [{"role": m["role"], "content": m["content"]} for m in self.messages]

    def clear(self) -> None:
        if self.on_clear:
            self.on_clear()
        self.summary = ""
        self.messages.clear()
        self.facts = SessionFacts()
        logger.info("Short-term memory cleared")

    def __len__(self) -> int:
        return len(self.messages)
