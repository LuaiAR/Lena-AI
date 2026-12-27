from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field
from enum import Enum


class SkillResultStatus(str, Enum):
    SUCCESS = "success"
    ERROR = "error"
    NEEDS_CONFIRMATION = "needs_confirmation"
    PARTIAL = "partial"


class SkillResult(BaseModel):
    status: SkillResultStatus
    message: str
    data: Optional[Any] = None
    needs_confirmation: bool = False
    confirmation_prompt: Optional[str] = None


class BaseSkill(ABC):
    """Base class for all Lena skills."""

    name: str = "base"
    description: str = "Base skill"
    version: str = "0.1.0"

    def __init__(self):
        self.enabled = True

    @abstractmethod
    def get_tools(self) -> List[Dict[str, Any]]:
        """
        Return list of OpenAI-compatible tool definitions.
        Each tool is a dict with type, function (name, description, parameters).
        """
        pass

    @abstractmethod
    async def execute(self, tool_name: str, arguments: Dict[str, Any]) -> SkillResult:
        """Execute a specific tool belonging to this skill."""
        pass

    def is_enabled(self) -> bool:
        return self.enabled
