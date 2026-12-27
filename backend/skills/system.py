import os
import platform
import psutil
from . import processes
import asyncio
from typing import Any, Dict, List
from .base import BaseSkill, SkillResult, SkillResultStatus
from loguru import logger


class SystemSkill(BaseSkill):
    name = "system"
    description = "Basic system information and process control"
    version = "0.1.0"

    def __init__(self, registry=None):
        super().__init__()
        self.registry = registry

    def get_tools(self) -> List[Dict[str, Any]]:
        return [
            *processes.TOOLS,
            processes.tool("discover_tools", "group", group={"enum": ["self_maintain", "rules", "experience"]}),
            {
                "type": "function",
                "function": {
                    "name": "get_system_info",
                    "description": "Get basic information about the operating system, CPU, RAM, and disk.",
                    "parameters": {
                        "type": "object",
                        "properties": {},
                        "required": []
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "list_processes",
                    "description": "List running processes (top by CPU or memory).",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "sort_by": {
                                "type": "string",
                                "enum": ["cpu", "memory"],
                                "default": "cpu"
                            },
                            "limit": {
                                "type": "integer",
                                "default": 15
                            }
                        },
                        "required": []
                    }
                }
            },
            {
                "type": "function",
                "x-hidden": True,
                "function": {
                    "name": "run_command",
                    "description": "Run a shell command and return stdout/stderr. Use with caution. Prefer specific skills when available.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "command": {
                                "type": "string",
                                "description": "The command to execute"
                            },
                            "timeout": {
                                "type": "integer",
                                "description": "Timeout in seconds",
                                "default": 30
                            }
                        },
                        "required": ["command"]
                    }
                }
            },
            {
                "type": "function",
                "x-hidden": True,
                "function": {
                    "name": "get_current_directory",
                    "description": "Return the current working directory of the assistant process.",
                    "parameters": {
                        "type": "object",
                        "properties": {},
                        "required": []
                    }
                }
            },
            {
                "type": "function",
                "x-hidden": True,
                "function": {
                    "name": "get_model_status",
                    "description": "Get detailed information about Lena's model/brain configuration, available brains, and current system resources.",
                    "parameters": {
                        "type": "object",
                        "properties": {},
                        "required": []
                    }
                }
            },
        ]

    async def execute(self, tool_name: str, arguments: Dict[str, Any]) -> SkillResult:
        try:
            if tool_name == "discover_tools":
                skill_registry = self.registry
                group = arguments["group"]
                tools = [t for t in skill_registry.get_all_tools(include_hidden=True)
                         if skill_registry.get_skill_for_tool(t["function"]["name"]).name == group]
                return SkillResult(status=SkillResultStatus.SUCCESS, message="Available tools", data=tools)
            if tool_name == "get_system_info":
                return self._get_system_info()
            elif tool_name == "list_processes":
                return self._list_processes(
                    arguments.get("sort_by", "cpu"),
                    arguments.get("limit", 15)
                )
            elif tool_name == "run_command":
                options = {k:v for k,v in arguments.items() if k != "command"}
                return await asyncio.to_thread(self._run_command, arguments["command"], **options)
            elif any(t["function"]["name"] == tool_name for t in processes.TOOLS):
                return await asyncio.to_thread(processes.execute, tool_name, arguments)
            elif tool_name == "get_current_directory":
                import os
                cwd = os.getcwd()
                return SkillResult(
                    status=SkillResultStatus.SUCCESS,
                    message=f"Current directory: {cwd}",
                    data={"cwd": cwd}
                )
            elif tool_name == "get_model_status":
                return self._get_model_status()
            else:
                return SkillResult(status=SkillResultStatus.ERROR, message=f"Unknown tool: {tool_name}")
        except Exception as e:
            logger.exception(f"SystemSkill error")
            return SkillResult(status=SkillResultStatus.ERROR, message=str(e))

    def _get_system_info(self) -> SkillResult:
        info = {
            "os": platform.system(),
            "os_release": platform.release(),
            "os_version": platform.version(),
            "architecture": platform.machine(),
            "hostname": platform.node(),
            "python": platform.python_version(),
            "cpu_count": psutil.cpu_count(logical=True),
            "cpu_percent": psutil.cpu_percent(interval=0.3),
            "memory": {
                "total_gb": round(psutil.virtual_memory().total / (1024**3), 2),
                "available_gb": round(psutil.virtual_memory().available / (1024**3), 2),
                "percent": psutil.virtual_memory().percent,
            },
            "disk": {
                "total_gb": round(psutil.disk_usage('/').total / (1024**3), 2),
                "used_gb": round(psutil.disk_usage('/').used / (1024**3), 2),
                "percent": psutil.disk_usage('/').percent,
            }
        }
        return SkillResult(
            status=SkillResultStatus.SUCCESS,
            message="System information retrieved",
            data=info
        )

    def _list_processes(self, sort_by: str = "cpu", limit: int = 15) -> SkillResult:
        processes = []
        for proc in psutil.process_iter(['pid', 'name', 'cpu_percent', 'memory_percent', 'status']):
            try:
                pinfo = proc.info
                processes.append(pinfo)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue

        key = "cpu_percent" if sort_by == "cpu" else "memory_percent"
        processes.sort(key=lambda x: x.get(key) or 0, reverse=True)

        return SkillResult(
            status=SkillResultStatus.SUCCESS,
            message=f"Top {limit} processes by {sort_by}",
            data={"processes": processes[:limit]}
        )

    def _run_command(self, command, **options):
        return processes.run("run_command", dict(command=command, **options))

    def _get_model_status(self) -> SkillResult:
        """Get model status information (single local brain)."""
        from pathlib import Path
        from bridge.model_catalog import DEFAULT
        from core.config import settings

        display = os.environ.get("LLM_DISPLAY_NAME", "unknown")
        models_dir = Path(os.getenv("LENA_MODELS") or settings.BASE_DIR / "Models")
        model = models_dir / os.getenv("LENA_MODEL_FILE", DEFAULT)
        if model.exists():
            size = f"{model.stat().st_size / (1024 * 1024):.1f} MB"
            status = "Available"
        else:
            size, status = "N/A", "Missing"

        mem = psutil.virtual_memory()
        return SkillResult(
            status=SkillResultStatus.SUCCESS,
            message=(
                f"**Lena Model Status**\n\n"
                f"**Current Brain**: {display}\n"
                f"**Model**: {model.name}: {size} - {status}\n"
                f"**Context**: {settings.LLM_CONTEXT_TOKENS} tokens\n"
                f"**System Resources**:\n"
                f"- RAM: {mem.available / (1024**3):.1f} GB available ({mem.percent}% used)"
            ),
            data={
                "current": display,
                "model": {"file": DEFAULT, "size": size, "status": status},
                "system": {
                    "ram_available_gb": round(mem.available / (1024**3), 2),
                    "ram_percent_used": mem.percent
                }
            }
        )
