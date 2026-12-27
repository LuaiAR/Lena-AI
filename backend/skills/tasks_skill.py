"""Five bookkeeping tools. No dispatch or automatic execution."""
import asyncio

from tasks.store import STATUSES
from .base import BaseSkill, SkillResult, SkillResultStatus as Status


def tool(name, description, properties, required=()):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties,
                       "required": list(required), "additionalProperties": False}}}


def compact(row):
    result = {key: row[key] for key in ("id", "title", "status", "project", "parent_id", "depends_on")
              if row[key]}
    if row["blockers"]:
        result["blockers"] = len(row["blockers"])
    return result


class TasksSkill(BaseSkill):
    name = "tasks"

    def __init__(self, store):
        super().__init__()
        self.store = store

    def get_tools(self):
        string = {"type": "string"}
        status = {"enum": list(STATUSES)}
        strings = {"type": "array", "items": string}
        return [
            tool("create_task", "Create a standalone task by default.",
                 dict(title=string, goal=string, project=string, parent_id={"type":"string","description":"Omit unless a subtask was requested. Use an existing task ID from list_tasks, never a project name."},
                      depends_on={"type":"array","items":string,"description":"Only existing prerequisite task IDs from list_tasks."}), ["title"]),
            tool("update_task", "Update task status, progress or blockers.",
                 dict(id=string, status=status, note=string, blockers=strings, depends_on=strings), ["id"]),
            tool("complete_task", "Mark a task done with a short result.",
                 dict(id=string, result=string), ["id", "result"]),
            tool("list_tasks", "List up to 15 matching tasks.", dict(status=status, project=string)),
            tool("next_task", "Show the next ready task and a conditional preview of later steps.", dict(project=string)),
        ]

    async def execute(self, tool_name, arguments):
        return await asyncio.to_thread(self._execute, tool_name, arguments)

    def _execute(self, name, args):
        schema = next((t["function"]["parameters"] for t in self.get_tools()
                       if t["function"]["name"] == name), None)
        if not schema or set(args) - schema["properties"].keys() or set(schema["required"]) - args.keys():
            return SkillResult(status=Status.ERROR, message="Invalid task arguments.")
        for key, value in args.items():
            kind = list if schema["properties"][key].get("type") == "array" else str
            if not isinstance(value, kind):
                return SkillResult(status=Status.ERROR, message="Invalid task argument type.")
        try:
            if name == "list_tasks":
                data = [compact(row) for row in self.store.select(**args)]
                message = f"{len(data)} tasks"
            elif name == "next_task":
                rows = self.store.preview(**args)
                data = dict(compact(rows[0]), goal=rows[0]["goal"]) if rows else None
                if len(rows) > 1:
                    data["if_prior_steps_succeed"] = [
                        {"id":r["id"], "title":r["title"]} for r in rows[1:]]
                message = "Next task" if rows else "No actionable task"
            else:
                if name == "create_task":
                    if isinstance(args.get("parent_id"),str) and not args["parent_id"].strip():
                        args = {key:value for key,value in args.items() if key!="parent_id"}
                    if args.get("parent_id"):
                        args = dict(args, parent_id=args["parent_id"].strip())
                    row, duplicate = self.store.create(**args)
                    message = "Task already completed" if duplicate else "Task created"
                elif name == "complete_task":
                    row = self.store.complete(**args)
                    message = "Task completed"
                else:
                    row = self.store.update(**args)
                    message = "Task updated"
                data = compact(row)
                if row["status"] == "done":
                    data["result"] = row["result"]
            return SkillResult(status=Status.SUCCESS, message=message + " (reference data only)", data=data)
        except ValueError as exc:
            from bridge.signals import TASK_ERRORS
            detail = TASK_ERRORS.get(str(exc))
            if detail:
                return SkillResult(status=Status.ERROR, message=str(exc),
                    data={"hint": detail + " Use list_tasks for exact IDs. Omit optional links for standalone tasks."})
            return SkillResult(status=Status.ERROR, message=str(exc))
        except OSError:
            return SkillResult(status=Status.ERROR, message="Task storage unavailable. No action started.")
