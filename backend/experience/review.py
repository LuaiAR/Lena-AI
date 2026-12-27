"""Local review only. Run python -m experience.review --help from backend."""
import argparse
import asyncio
import json
from copy import deepcopy

from core.config import settings
from memory.long_term import LongTermMemory
from rules.store import Store, now, writer
from skills.approval import approve
from skills.base import SkillResultStatus
from skills.registry import SkillRegistry
from skills.rules_skill import RulesSkill
from .store import ExperienceStore, SCOPES, active, flag, validate


async def review(store, key, decision, *, scope=None, improvement=None, note_id=None,
                 tool=None, action=None, memory=None):
    store.refresh()
    if store.corrupt or decision not in ("approve", "reject", "scope"):
        raise ValueError("Review unavailable")
    original = next((row for row in store.rows if row["id"] == key), None)
    if not original or original["approval"] != "pending":
        raise ValueError("Select a pending record")
    row = deepcopy(original)
    if scope is not None:
        row["scope"] = scope
    if improvement is not None:
        row["improvement"] = improvement
    if decision != "scope":
        row.update(approval="approved" if decision == "approve" else "rejected", reviewed_at=now())
    validate(row)
    scope = row["scope"]
    proposal = None
    if decision == "approve":
        if not active(row):
            raise ValueError("Temporary record expired")
        if scope in ("preference", "project_rule", "general_rule") and not row["improvement"].strip():
            raise ValueError("Supply an improvement for promotion")
        if scope in ("project_rule", "general_rule"):
            if not tool or action not in ("warn", "block", "require_approval"):
                raise ValueError("Choose a tool pattern and proposed rule action")
            proposal = dict(name="Experience " + key, match={"tools": [tool]}, action=action,
                            scope="global" if scope == "general_rule" else "project:" + row["project"],
                            message=row["improvement"])
        elif scope == "incorrect_info" and not note_id:
            raise ValueError("Specify the related memory ID")
    payload = dict(original=original, proposed=row, pending_rule=proposal, related_note=note_id)
    if not await approve(store, "local_experience_" + decision, payload):
        return False
    with store.lock, writer(store.root):
        store.refresh()
        rows = deepcopy(store.rows)
        current = next((r for r in rows if r["id"] == key), None)
        if store.corrupt or current != original:
            raise ValueError("Experience changed during review")
        current.update(row)
        if decision == "approve":
            if proposal:
                rules = Store(store.root.parent, store.project)
                registry = SkillRegistry(rules)
                registry.register(RulesSkill(rules))
                if not any(r["name"] == proposal["name"] for r in rules.rows):
                    receipt = await registry.execute_tool("propose_rule", proposal)
                    if receipt.status != SkillResultStatus.SUCCESS:
                        raise ValueError("Rule proposal refused")
            elif scope in ("preference", "incorrect_info"):
                if memory is None:
                    memory = LongTermMemory(offline=True)
                if scope == "preference":
                    memory.add(row["improvement"], category="preference", metadata={"experience": key})
                else:
                    memory.mark_for_review(note_id)
            flag(rows, current)
        store._save(rows)
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("decision", choices=["list", "approve", "reject", "scope"])
    parser.add_argument("key", nargs="?")
    parser.add_argument("--scope", choices=SCOPES)
    parser.add_argument("--improvement")
    parser.add_argument("--note-id")
    parser.add_argument("--tool")
    parser.add_argument("--action", choices=["warn", "block", "require_approval"])
    args = vars(parser.parse_args())
    store = ExperienceStore(settings.DATA_DIR, settings.BASE_DIR.name)
    if args["decision"] == "list":
        print(json.dumps(store.rows, indent=2))
    else:
        try:
            print("Saved" if asyncio.run(review(store, **args)) else "Cancelled")
        except (OSError, ValueError, RuntimeError) as exc:
            parser.error(str(exc))


if __name__ == "__main__":
    main()
