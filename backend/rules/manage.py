"""Local-only controls. From backend run python -m rules.manage --help."""
import argparse
import asyncio
import json

from core.config import settings
from evals.manage import gate
from skills.approval import approve
from .store import Store
from .engine import compile_rules


async def manage(store, action, target):
    revision, rows = store.snapshot()
    if store.corrupt:
        raise ValueError("Corrupt rules.json is read-only")
    if action == "rollback":
        replacement = store.historical(int(target))
        review = {"current": rows, "restore": replacement, "history_revision": int(target)}
        rows = replacement
    else:
        rule = next((r for r in rows if r["id"] == target), None)
        if rule is None or action not in ("activate", "disable", "delete"):
            raise ValueError("Unknown rule or operation")
        review = {"current": rule.copy()}
        if action == "delete":
            rows.remove(rule)
        else:
            rule.update(status="active" if action == "activate" else rule["status"],
                        enabled=action == "activate", version=rule["version"] + 1)
            review["proposed"] = rule
    compile_rules(rows)
    review.update(file=str(store.path), revision=revision)
    if action in ("activate", "rollback"):
        failure = await asyncio.to_thread(gate, store, rows)
        if failure:
            review["regression_failure"] = failure
            await approve(store, "local_rule_blocked", review, warning="Regression gate failed. No changes allowed.")
            store.audit("local_rule_" + action, {}, None, "blocked", "management", action)
            return False
    approved = await approve(store, "local_rule_" + action, review)
    if approved:
        store._commit(revision, rows)
    store.audit("local_rule_" + action, {}, None if action == "rollback" else rule,
                "approved" if approved else "denied", "management", action)
    return approved


async def rollback(store, revision):
    return await manage(store, "rollback", revision)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("list", "activate", "disable", "delete", "rollback"))
    parser.add_argument("target", nargs="?", help="Rule ID or history revision for rollback")
    args = parser.parse_args()
    store = Store(settings.DATA_DIR, settings.BASE_DIR.name)
    if args.action == "list":
        revision, rules = store.snapshot()
        print(json.dumps(dict(project=store.project, revision=revision, rules=rules,
                              history=sorted(p.stem for p in store.history.glob("*.json"))), indent=2))
    elif not args.target:
        parser.error("Missing rule ID or history revision")
    else:
        try:
            print("Saved" if asyncio.run(manage(store, args.action, args.target)) else "Cancelled")
        except (ValueError, OSError) as exc:
            parser.error(str(exc))


if __name__ == "__main__":
    main()
