"""Open-commitment bookkeeping: list what is owed, close what is done."""
import asyncio
from datetime import datetime

from core import commitments_db
from .base import BaseSkill, SkillResult, SkillResultStatus as Status

STATUSES = ("resolved", "retired", "cancelled")


def _tool(name, description, properties, required):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties,
                       "required": list(required), "additionalProperties": False}}}


class CommitmentsSkill(BaseSkill):
    name = "commitments"
    description = "List and close open commitments"

    def __init__(self, db=None):
        super().__init__()
        self._db = db  # None -> module-level store (used by the orchestrator)

    def _open_items(self):
        return self._db.open_items() if self._db is not None else commitments_db.open_items()

    def _resolve(self, needle, status):
        if self._db is not None:
            return self._db.resolve(needle, status)
        return commitments_db.resolve(needle, status)

    def get_tools(self):
        string = {"type": "string"}
        return [
            _tool("list_commitments", "Open commitments the user still owes, newest first.", {}, []),
            _tool("resolve_commitment",
                  "Close an open commitment after the user says it is done or wants it dropped. "
                  "match is a short phrase from the commitment's text (case-insensitive substring).",
                  dict(match=string,
                       status={"enum": list(STATUSES),
                               "description": "Use 'resolved' when it was completed, 'retired' or 'cancelled' when dropped."}),
                  ["match"]),
        ]

    async def execute(self, tool_name, arguments):
        return await asyncio.to_thread(self._execute, tool_name, arguments)

    def _execute(self, name, args):
        if not isinstance(args, dict) or set(args) - {"match", "status"}:
            return SkillResult(status=Status.ERROR, message="Invalid commitment arguments.")
        try:
            if name == "list_commitments":
                items = self._open_items()
                lines = [f"[{datetime.fromtimestamp(i.get('ts') or 0).strftime('%Y-%m-%d')}] "
                         f"{i.get('text', '').strip()}" for i in items]
                return SkillResult(status=Status.SUCCESS,
                                   message="\n".join(lines) or "No open commitments.",
                                   data=items)
            if name == "resolve_commitment":
                match = str(args.get("match") or "").strip()
                status = str(args.get("status") or "resolved").lower()
                if not match:
                    return SkillResult(status=Status.ERROR, message="Provide a match phrase.")
                if status not in STATUSES:
                    return SkillResult(status=Status.ERROR,
                                       message=f"status must be one of {STATUSES}.")
                count = self._resolve(match, status)
                if not count:
                    return SkillResult(status=Status.SUCCESS,
                                       message=f"No open commitment matches '{match}'.")
                return SkillResult(status=Status.SUCCESS,
                                   message=f"Closed {count} open commitment(s) as {status}.")
            return SkillResult(status=Status.ERROR, message=f"Unknown tool {name}.")
        except Exception:
            return SkillResult(status=Status.ERROR, message="Commitment bookkeeping failed.")
