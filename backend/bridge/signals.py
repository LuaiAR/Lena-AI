"""Structured, redacted HUD evidence and recommendations. Never execute a suggestion."""
import json
import re
from collections import Counter
from datetime import datetime, timedelta

from .graph import clean, uid

TASK_ERRORS = {
    "Unknown parent ID":"The parent task does not exist. Which existing task should I use, or should this be standalone?",
    "Unknown dependency ID":"A dependency does not exist. Which existing task should be completed first?",
    "Unknown task ID":"That task does not exist. Which task in the current list did you mean?",
    "Dependency cycle refused":"The tasks would depend on each other. Choose a different prerequisite.",
}
NOTES = {
    "knowledge_summary":"Read the current knowledge index and source decisions.",
    "insights_summary":"Checked new and reviewed ideas in Neural Core.",
    "learn_skill":"Workflow saved for reuse.",
    "local_clock":"Read the Windows date, time and UTC offset.",
    "system_info":"Read local hardware and memory information.",
    "skill_inventory":"Checked enabled skills and available tools.",
    "calculation":"Calculated locally.",
    "scheduling":"Checked the schedule locally.",
    "create_task":"Created a pending task.",
    "propose_rule":"Draft saved. Activation still requires review.",
    "workflow":"Loaded a saved workflow as reference.",
    "model":"Answered using the local model.",
}


def receipts(rows):
    seen = Counter()
    result = []
    for r in rows[:50]:
        tool, status = clean(r["tool"]), clean(r["status"])
        msg = str(r.get("message",""))
        seen[tool] += 1
        if status=="success":
            detail = NOTES.get(tool,"Completed successfully.")
            if msg.startswith("Task already completed"):
                detail = "Already completed. No duplicate was added."
        elif status == "pending":
            detail = "Awaiting local approval. Nothing was executed."
        elif msg in TASK_ERRORS:
            detail = TASK_ERRORS[msg]
        elif msg.startswith("Execution timed out"):
            detail = "Command timed out. Check partial outputs before retrying."
        elif msg.startswith("Application not found"):
            detail = "Application not found. Check the installed executable path."
        elif msg.startswith("Wrong model source"):
            detail = "Skipped a different model source. The requested file is still required."
        elif re.fullmatch(r"Exit code -?\d+", msg):
            detail = "Command failed with " + msg.lower() + "."
        elif msg.startswith("Blocked by rule"):
            status, detail = "blocked","A rule prevented this action. Review Rules."
        elif "approval was not granted" in msg.lower():
            status, detail = "cancelled","Local approval was declined or timed out."
        elif tool=="learn_skill":
            detail = "Workflow was not saved. Check the name and steps."
        elif tool=="model":
            detail = "Local model unavailable. Check the server."
        else:
            detail = "Action failed. No further diagnostic was available."
        result.append(dict(tool=tool,status=status,detail=detail,attempt=seen[tool]))
    return result


def failures(data):
    """Consecutive errors per tool among recent audited attempts, reset by success."""
    path=data/"rules/audit.jsonl"
    if not path.is_file():
        return {}
    with path.open("rb") as stream:
        stream.seek(max(0,path.stat().st_size-65536))
        lines=stream.read().splitlines()[-200:]
    errors={}
    cutoff=datetime.now().astimezone()-timedelta(days=7)
    for line in lines:
        try:
            r=json.loads(line)
            if r["phase"]!="pre" or datetime.fromisoformat(r["time"])<cutoff:
                continue
            tool=r["tool"]
            if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,80}",tool):
                continue
            if r["outcome"]=="success":
                errors.pop(tool,None)
            elif r["outcome"]=="error":
                errors.setdefault(tool,[]).append(r["time"])
        except (TypeError,KeyError,ValueError):
            continue
    return {k:v for k,v in errors.items() if len(v)>=2}


def recommendations(core, rules):
    existing={t for rule in rules for t in rule.get("match",{}).get("tools",[])}
    active={s["function"]["name"] for s in core.registry.get_all_tools()}
    path=core.data/"rules/suggestion-decisions.json"
    dismissed=json.loads(path.read_bytes()) if path.exists() else []
    proposals={}
    def add(tool,reason,origin,match=None):
        if tool in existing or tool not in active or tool in proposals:
            return
        key=uid("suggestion",(tool,origin))
        if key in dismissed:
            return
        target = ("using "+tool.replace("_"," ")) if not match else "linking a new task to a parent"
        proposals[tool]=dict(kind="suggestion",id=key,title="Ask before "+target,
            detail=reason+" Require confirmation for "+target+" in this project.", status="Suggested",
            draft=dict(name="Confirm "+target,action="require_approval",phase="pre",
                       scope="project:"+core.registry.rules.project,match=dict(tools=[tool],**(match or {})),
                       message="Check the target and inputs before proceeding."))
    lessons=core.lessons()
    for lesson in lessons:
        if lesson["approval"]=="rejected":
            continue
        if lesson["source"]=="user_correction":
            tool=lesson.get("action","")
            if tool not in active:
                mentioned=set(re.findall(r"\b[a-z][a-z0-9_]+\b",lesson["correction"].lower())) & active
                tool=next(iter(mentioned)) if len(mentioned)==1 else ""
            if tool:
                add(tool,"You corrected a request involving "+tool+".",lesson["id"])
        elif lesson["approval"]=="approved" and lesson["action"]=="create_task" and lesson["error"]=="Unknown parent ID":
            add("create_task","A parent reference failed validation.",lesson["id"],{"regex":{"parent_id":".+"}})
    for tool,dates in failures(core.data).items():
        if tool=="create_task" and not any(r["approval"]=="approved" and r["action"]==tool and r["error"]=="Unknown parent ID" for r in lessons):
            add(tool,f"{len(dates)} task creation errors. Review the fields before saving.",dates[0])
    return list(proposals.values())[:8]


def observations(core, messages, tasks, lessons):
    items=[]
    def add(kind, key, title, detail):
        items.append(dict(kind=kind,id=uid("insight",(kind,key)),title=title,detail=detail))
    for tool,dates in failures(core.data).items():
        tip="Review the inputs before trying again."
        if tool=="create_task":
            known = any(r.get("action")==tool and r.get("error")=="Unknown parent ID" for r in lessons)
            tip=("A recorded failure referenced a missing parent. " if known else "")+"Pick an existing parent in Tasks or create a standalone task."
        add("Repeated failure",(tool,dates[0]),tool.replace("_"," ").capitalize()+" failed repeatedly",
            f"{len(dates)} failed calls with no later success in the recent audit. "+tip)
    # Find shared topics across distinct requests without saving the conversation.
    ignored=set("could please would should these those there their about again something after before start check using working thing which every where really learn skill today create current other still going think already needed always never".split())
    requests=set()
    for m in messages[-24:]:
        body=m.get("content")
        if m.get("role")!="user" or not isinstance(body,str):
            continue
        requests.add(" ".join(body.casefold().split())[:400])
    terms=Counter(w for s in requests for w in sorted(set(re.findall(r"\b[a-z]{5,24}\b",s))-ignored))
    for word,n in terms.most_common(8):
        if n<2:
            break
        count=sum(t["status"] not in ("done","cancelled") and word in t["title"].casefold() for t in tasks)
        if count:
            tip=f"{count} open tasks also mention it. Review them before creating another."
        elif n>=3:
            tip="Consider saving the repeated steps as a workflow."
        else:
            continue
        add("Conversation",word,"Follow up on "+word,f"{n} distinct recent requests mention {word}. "+tip)
        break
    return items[:5]


async def choose(core,key,choice):
    from rules.store import atomic
    rows=core.registry.rules.snapshot()[1]
    row=next((r for r in recommendations(core,rows) if r["id"]==key),None)
    if not row:
        return "Suggestion already handled or no longer relevant."
    if choice=="dismiss":
        path=core.data/"rules/suggestion-decisions.json"
        path.parent.mkdir(exist_ok=True,parents=True)
        prior=json.loads(path.read_bytes()) if path.exists() else []
        atomic(path,json.dumps((prior+[key])[-500:]).encode())
        return "Suggestion dismissed."
    if choice!="propose":
        raise ValueError()
    result=await core.registry.execute_tool("propose_rule",row["draft"])
    if result.status=="success":
        path=core.data/"rules/suggestion-decisions.json"
        prior=json.loads(path.read_bytes()) if path.exists() else []
        atomic(path,json.dumps((prior+[key])[-500:]).encode())
        return "Draft added to Needs you. Review to activate."
    return "Draft was not saved. Check for conflicting rules."
