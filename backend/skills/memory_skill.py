import asyncio
"""
Memory skill – allows the agent to deliberately store and recall information.
"""

from typing import Any, Dict, List
from .base import BaseSkill, SkillResult, SkillResultStatus
from loguru import logger


class MemorySkill(BaseSkill):
    name = "memory"
    description = "Store and recall important information about the user, projects, and preferences"
    version = "0.1.0"

    def __init__(self, long_term_memory):
        super().__init__()
        self.ltm = long_term_memory

    def get_tools(self) -> List[Dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": "remember",
                    "description": "Store an important fact, preference, project detail, or decision in long-term memory.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "content": {
                                "type": "string",
                                "description": "The information to remember"
                            },
                            "category": {
                                "type": "string",
                                "enum": ["preference", "project", "person", "decision", "fact", "general"],
                                "default": "general"
                            },
                            "importance": {
                                "type": "integer",
                                "description": "1-10 how important this is",
                                "default": 6
                            }
                        },
                        "required": ["content"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "recall",
                    "description": "Search long-term memory for relevant information.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {
                                "type": "string",
                                "description": "What to search for"
                            },
                            "limit": {
                                "type": "integer",
                                "default": 5
                            }
                        },
                        "required": ["query"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "list_memories",
                    "description": "List recent or category-filtered memories.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "category": {
                                "type": "string",
                                "description": "Optional category filter"
                            }
                        },
                        "required": []
                    }
                }
            },
        ]

    async def execute(self, tool_name: str, arguments: Dict[str, Any]) -> SkillResult:
        try:
            if tool_name == "remember":
                content = arguments["content"]
                category = arguments.get("category", "general")
                importance = arguments.get("importance", 6)
                added = await asyncio.to_thread(self.ltm.add, content, category=category, importance=importance,
                                                 metadata={"source": "Conversation"})
                return SkillResult(
                    status=SkillResultStatus.SUCCESS,
                    message="Memory saved." if added else "That note was already saved."
                )

            elif tool_name == "recall":
                query = arguments["query"]
                limit = arguments.get("limit", 5)
                results = await asyncio.to_thread(self.ltm.search, query, limit=limit)
                if not results:
                    return SkillResult(
                        status=SkillResultStatus.SUCCESS,
                        message="No relevant memories found.",
                        data=[]
                    )
                return SkillResult(
                    status=SkillResultStatus.SUCCESS,
                    message=f"Found {len(results)} memories",
                    data=results
                )

            elif tool_name == "list_memories":
                category = arguments.get("category")
                results = await asyncio.to_thread(self.ltm.available, category)
                return SkillResult(
                    status=SkillResultStatus.SUCCESS,
                    message=f"{len(results)} memories",
                    data=results[-20:]  # last 20
                )

            return SkillResult(status=SkillResultStatus.ERROR, message=f"Unknown tool: {tool_name}")
        except Exception as e:
            logger.exception("MemorySkill error")
            return SkillResult(status=SkillResultStatus.ERROR, message=str(e))
