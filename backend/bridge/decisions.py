"""Server-side review. The HUD supplies opaque row IDs, never file paths or commands."""
import asyncio
import json
from pathlib import Path

from rules.store import atomic, writer
from skills.approval import approve
from knowledge.store import source_id, retention
from .graph import clean, uid


def knowledge_rows(data, docs):
    state = retention(data/"knowledge")
    rows = []
    for doc in docs:
        key = source_id(doc["source"],doc["version"])
        status = doc["status"]
        decision = state.get(key)
        if not decision and state.get("auto"):
            decision = "discard" if status in ("flagged","outdated") else "keep"
        rows.append(dict(id=key,kind="knowledge",title=clean(doc["label"]),status=status,
                         detail=clean(doc["excerpt"]),decision=decision or "",folder=clean(Path(doc["source"]).parent.name)))
    return rows, bool(state.get("auto"))


def group_id(rows):
    return uid("group", sorted(r["id"] for r in rows if r["status"]=="assumed" and not r["decision"]))


async def knowledge(core, key, choice):
    if choice not in ("keep","discard","restore","auto","manual"):
        raise ValueError()
    panel = await asyncio.to_thread(core.panel,"knowledge")
    if choice in ("auto","manual"):
        entries = []
        if not await approve(core,"knowledge_sorting",dict(mode=choice,
                effect="Auto uses ordinary sources as unverified references and excludes flagged or retired sources. Manual choices take priority.")):
            return "Cancelled"
    else:
        entries = [r for r in panel["rows"] if r["id"]==key]
        if key==panel["assumedId"]:
            entries = [r for r in panel["rows"] if r["status"]=="assumed" and not r["decision"]]
        if not entries:
            return "List changed. Refresh before deciding."
        if not await approve(core,"knowledge_review",dict(choice=choice,count=len(entries),
                sources=[r["title"] for r in entries[:12]],effect="Index only. No original files change. Kept sources stay untrusted.")):
            return "Cancelled"
    root = core.data/"knowledge"
    with writer(root):
        state = retention(root)
        if not entries:
            state["auto"] = choice=="auto"
        for row in entries:
            if choice=="restore":
                state.pop(row["id"],None)
            else:
                state[row["id"]]=choice
        atomic(root/"retention.json",json.dumps(state).encode())
    return "Updated knowledge preferences."


async def decide(core, key, kind, action):
    if kind=="knowledge":
        return await knowledge(core,key,action)
    if action not in ("approve","reject"):
        raise ValueError()
    pending = await asyncio.to_thread(core.panel,"overview")
    selected = next(r for r in pending["rows"] if r["id"]==key and r["kind"]==kind)
    yes = action=="approve"
    if kind=="lesson":
        from experience.review import review
        row = next(r for r in core.lessons() if uid(kind,r["id"])==key)
        ok = await review(core.bot.experiences,row["id"],action,scope="workflow" if yes else None)
    elif kind=="rule":
        from rules.manage import manage
        row = next(r for r in core.registry.rules.snapshot()[1] if uid(kind,r["id"])==key)
        ok = await manage(core.registry.rules,"activate" if yes else "delete",row["id"])
    elif kind=="skill":
        path = next(p for p in (core.data/"skills/proposals").glob("*.json")
                    if not p.is_symlink() and uid(kind,p.stem)==key)
        old = path.read_bytes()
        item = json.loads(old)
        if item["status"]!="pending":
            raise ValueError()
        if yes:
            sequence = item["tools"]
            from agent.local_brain import workflow_steps
            available = {spec["function"]["name"] for spec in core.registry.get_all_tools()}
            if any(t not in available for t in sequence):
                return "A required tool is unavailable. Enable it before saving."
            result = await core.registry.execute_tool("learn_skill",dict(
                name=("Workflow "+" then ".join(sequence))[:100],
                steps=workflow_steps(sequence)))
            if result.status!="success":
                return clean(result.message)
        elif not await approve(core,"decline_workflow",selected):
            return "Cancelled"
        if path.read_bytes()!=old:
            raise ValueError()
        item["status"]="approved" if yes else "rejected"
        atomic(path,json.dumps(item).encode())
        ok=True
    else:
        raise ValueError()
    return "Decision recorded." if ok else "Cancelled or blocked by validation."
