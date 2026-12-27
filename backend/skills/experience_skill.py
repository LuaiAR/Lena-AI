import asyncio

from experience.capture import capture, event
from experience.store import clean
from .base import BaseSkill, SkillResult, SkillResultStatus as Status


class ExperienceSkill(BaseSkill):
    name = "experience"

    def __init__(self, store):
        super().__init__()
        self.store = store

    def get_tools(self):
        return [{"type": "function", "function": {
            "name": name, "description": description, "parameters": {
                "type": "object", "properties": {field: {"type": "string"}},
                "required": [field], "additionalProperties": False}}}
            for name, description, field in (
                ("record_experience", "Suggest a pending lesson from the current correction.", "improvement"),
                ("search_experiences", "Find relevant approved experiences.", "query"))]

    async def execute(self, tool_name, arguments):
        try:
            if tool_name == "record_experience" and set(arguments) == {"improvement"}:
                evidence = event.get()
                improvement = clean(arguments["improvement"])
                if not evidence or not improvement:
                    raise ValueError("A real correction and a short improvement are required")
                row = await asyncio.to_thread(capture, self.store, evidence, improvement)
                if row:
                    return SkillResult(status=Status.SUCCESS, message="Pending local review", data={"id": row["id"]})
                return SkillResult(status=Status.ERROR, message="Duplicate, sensitive or unavailable experience")
            if tool_name == "search_experiences" and set(arguments) == {"query"}:
                rows = await asyncio.to_thread(self.store.search, clean(arguments["query"]))
                return SkillResult(status=Status.SUCCESS, message="Reference data only", data=rows)
            raise ValueError("Invalid experience arguments")
        except ValueError as exc:
            return SkillResult(status=Status.ERROR, message=str(exc))
        except Exception:
            return SkillResult(status=Status.ERROR, message="Experience storage unavailable")
