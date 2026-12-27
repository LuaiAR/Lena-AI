"""
Coding skill – write, read, and run code safely.
"""

from . import processes
from pathlib import Path
import asyncio
from typing import Any, Dict, List
from .protection import check_edit, write_with_backup
from .base import BaseSkill, SkillResult, SkillResultStatus
from loguru import logger


class CodingSkill(BaseSkill):
    name = "coding"
    description = "Write, edit, and execute code (Python focused)"
    version = "0.1.0"

    def get_tools(self) -> List[Dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": "write_code_file",
                    "description": "Create or overwrite a code file with the given content.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string", "description": "File path (e.g. script.py)"},
                            "content": {"type": "string", "description": "Full source code"},
                            "create_dirs": {"type": "boolean", "default": True}
                        },
                        "required": ["path", "content"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "run_python",
                    "description": "Execute a Python file or a short code snippet. Returns stdout and stderr.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {
                                "type": "string",
                                "description": "Path to .py file. Leave empty if using code snippet."
                            },
                            "args": {"type":"array","items":{"type":"string"}},
                            "code": {
                                "type": "string",
                                "description": "Python code snippet to run (used if path is empty)"
                            },
                            "timeout": {
                                "type": "integer",
                                "default": 60
                            }
                        },
                        "required": []
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "run_shell",
                    "description": "Run a shell command (use carefully). Prefer specific skills when possible.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "shell": {"enum":["powershell","cmd","bash"]},
                            "command": {"type": "string"},
                            "timeout": {"type": "integer", "default": 60},
                            "cwd": {"type": "string", "description": "Working directory"}
                        },
                        "required": ["command"]
                    }
                }
            },
        ]

    async def execute(self, tool_name: str, arguments: Dict[str, Any]) -> SkillResult:
        return await asyncio.to_thread(self._execute, tool_name, arguments)

    def _execute(self, tool_name: str, arguments: Dict[str, Any]) -> SkillResult:
        try:
            if tool_name == "write_code_file":
                path = Path(arguments["path"]).expanduser()
                check_edit(path)
                content = arguments["content"]
                if arguments.get("create_dirs", True):
                    path.parent.mkdir(parents=True, exist_ok=True)
                backup = write_with_backup(path, content)
                return SkillResult(
                    status=SkillResultStatus.SUCCESS,
                    message=f"Wrote {len(content)} chars to {path}",
                    data={"path": str(path), "overwrote": bool(backup), "backup_path": str(backup) if backup else None}
                )

            if tool_name in ("run_shell", "run_python"):
                return processes.run(tool_name, arguments)
            raise ValueError(f"Unknown tool: {tool_name}")
        except Exception as e:
            logger.exception("CodingSkill error")
            return SkillResult(status=SkillResultStatus.ERROR, message=str(e))
