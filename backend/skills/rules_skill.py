from uuid import uuid4

from rules.store import now
from .base import BaseSkill, SkillResult, SkillResultStatus as Status


class RulesSkill(BaseSkill):
    name = "rules"

    def __init__(self, store):
        super().__init__()
        self.store = store

    def get_tools(self):
        fields = {k: {"type": "string"} for k in ("name", "description", "scope", "message")}
        fields.update(priority={"type": "integer"}, phase={"enum": ["pre", "post"]},
                      action={"enum": ["block", "warn", "require_approval", "allow"]},
                      match={"type": "object", "properties": {
                          "tools": {"type": "array", "items": {"type": "string"}},
                          "path": {"type": "string"}, "skill": {"type": "string"},
                          "regex": {"type": "object", "additionalProperties": {"type": "string"}}},
                          "required": ["tools"]})
        return [{"type": "function", "function": {
            "name": "propose_rule", "description": "Suggest a pending rule for local review.",
            "parameters": {"type": "object", "properties": fields, "required": ["name", "match", "action"],
                           "additionalProperties": False}}},
            {"type": "function", "function": {"name": "list_rules", "description": "List local rules.",
             "parameters": {"type": "object", "properties": {}}}}]

    async def execute(self, tool_name, arguments):
        revision, rows = self.store.snapshot()
        if tool_name == "list_rules":
            return SkillResult(status=Status.SUCCESS, message=f"{len(rows)} rules",
                               data={"revision": revision, "rules": rows})
        allowed = {"name", "description", "priority", "phase", "scope", "action", "message", "match"}
        if tool_name != "propose_rule" or set(arguments) - allowed:
            return SkillResult(status=Status.ERROR, message="Only new pending proposals are permitted")
        rule = dict(id=uuid4().hex, version=1, created_at=now(), status="pending", enabled=False,
                    source="proposal", description="", scope="global", priority=0, phase="pre", message="")
        rule.update(arguments)
        self.store._commit(revision, rows + [rule])
        return SkillResult(status=Status.SUCCESS, message="Pending local review", data=rule)
