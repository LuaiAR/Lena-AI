"""P37 project mode: three tools over the persistent project store.

Deliberately small - the schema budget is tight - so ``update_project``
creates on first use and carries every mutable field, while ``project_brief``
joins the task store to show the project's open tasks next to its state.
"""
import asyncio

from loguru import logger

from core.projects_db import STATUSES, ProjectsDB
from .base import BaseSkill, SkillResult, SkillResultStatus as Status


def tool(name, description, properties, required=()):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties,
                       "required": list(required), "additionalProperties": False}}}


def compact(row, task_store=None):
    data = {key: row[key] for key in ("name", "status", "objective", "updated_at")
            if row[key]}
    if row["state"]:
        data["state"] = row["state"]
    if row["decisions"]:
        data["recent_decisions"] = [d["text"] for d in row["decisions"][-5:]]
    if row["files"]:
        data["files"] = row["files"]
    if task_store is not None:
        try:
            rows = [t for t in task_store.select(project=row["name"])
                    if t["status"] not in ("done", "cancelled")]
            data["open_tasks"] = len(rows)
        except Exception as exc:
            logger.debug("Project task join skipped: {}", type(exc).__name__)
    return data


class ProjectsSkill(BaseSkill):
    name = "projects"
    description = "Persistent per-project working sets"

    def __init__(self, store: ProjectsDB, task_store=None):
        super().__init__()
        self.store = store
        self.task_store = task_store

    def get_tools(self):
        string = {"type": "string"}
        status = {"enum": list(STATUSES)}
        strings = {"type": "array", "items": string}
        return [
            tool("update_project", "Create or update a project working set so work survives sessions.",
                 dict(name=string, objective=string,
                      state={"type": "string", "description": "Where the work stands now."},
                      status=status, decisions=strings, files=strings), ["name"]),
            tool("list_projects", "List projects with status and last state.",
                 dict(status=status)),
            tool("project_brief", "Full dossier for one project, incl. open tasks.",
                 dict(name=string), ["name"]),
        ]

    async def execute(self, tool_name, arguments):
        return await asyncio.to_thread(self._execute, tool_name, arguments)

    def _execute(self, name, args):
        schema = next((t["function"]["parameters"] for t in self.get_tools()
                       if t["function"]["name"] == name), None)
        if not schema or set(args) - schema["properties"].keys() or set(schema["required"]) - args.keys():
            return SkillResult(status=Status.ERROR, message="Invalid project arguments.")
        for key, value in args.items():
            prop = schema["properties"][key]
            if prop.get("type") == "array":
                if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                    return SkillResult(status=Status.ERROR, message="Invalid project argument type.")
            elif not isinstance(value, str):
                return SkillResult(status=Status.ERROR, message="Invalid project argument type.")
        try:
            if name == "list_projects":
                rows = self.store.all(**args)
                data = [compact(row, self.task_store) for row in rows]
                message = f"{len(data)} projects"
            elif name == "project_brief":
                row = self.store.get(args["name"])
                if row is None:
                    return SkillResult(status=Status.ERROR, message="Unknown project.",
                                       data={"hint": "Use list_projects for exact names, "
                                                     "or update_project to create it."})
                data = compact(row, self.task_store)
                message = "Project brief"
            else:
                row, created = self.store.upsert(**args)
                data = compact(row, self.task_store)
                message = "Project created" if created else "Project updated"
            return SkillResult(status=Status.SUCCESS, message=message + " (reference data only)",
                               data=data)
        except ValueError as exc:
            return SkillResult(status=Status.ERROR, message=str(exc))
        except OSError:
            return SkillResult(status=Status.ERROR, message="Project storage unavailable. No action started.")
