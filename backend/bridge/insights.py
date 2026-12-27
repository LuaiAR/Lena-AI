"""Local, evidence-based suggestions. Decisions never authorize actions."""
import asyncio
from collections import Counter, defaultdict
from datetime import datetime, timedelta
import json
import re

from rules.store import atomic
from .graph import clean, uid
from .signals import observations


def day(value):
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone().date()
    except (ValueError, AttributeError, TypeError):
        return None


def generate(tasks, lessons, ideas, messages, today):
    found = []
    def add(kind, key, title, detail):
        title, detail = clean(title, 118), clean(detail, 430)
        if title and detail:
            found.append(dict(kind=kind, id=uid("insight", (kind,key)), title=title, detail=detail))

    opened = [t for t in tasks if t["status"] not in ("cancelled","done") and t.get("project") != "Insights"]
    issues = Counter(b for t in opened for b in {s.strip().casefold() for s in t["blockers"] if s.strip()})
    for reason, count in issues.most_common(3):
        if count >= 2:
            add("Recurring blocker", reason, "Resolve a shared blocker",
                f"{count} tasks mention “{reason[:130]}”. Check the shared prerequisite before resuming them.")
    for idea in ideas:
        add("Discovery", idea["id"], idea["title"], idea["detail"])
    for t in opened:
        stamp = day(t["updated_at"])
        if stamp and (today-stamp).days >= 7:
            add("Unfinished work", (t["id"],t["updated_at"]), "Review " + t["title"],
                f"Last updated {stamp}. Check whether the next step is still relevant or the task can be closed.")
    scopes = Counter(r["scope"] for r in lessons if r.get("scope"))
    for scope, count in scopes.most_common(2):
        if count >= 2:
            advice = next((r["improvement"] or r["correction"] for r in lessons if r["scope"]==scope
                           and (r["improvement"] or r["correction"])), "")
            if advice:
                add("Lessons", (scope,advice), "Review a recurring correction",
                    f"{count} lessons in {scope}. Consider a checklist based on this lesson: {advice[:160]}")
    projects = Counter(t["project"] for t in opened if t["project"])
    for project, count in projects.most_common(2):
        if count >= 3:
            add("Workflow", project, "Narrow the focus in " + project,
                f"{count} open tasks share this project. Choose one unblocked milestone before adding more work.")
    groups = defaultdict(set)
    for t in opened:
        if t["project"]:
            for word in re.findall(r"\b[a-z][a-z0-9]{4,}\b", t["title"].lower()):
                if word not in "about after before build check create finish first review update project implement change setup remove start improve tests files their these other".split():
                    groups[word].add(t["project"])
    for word, names in sorted(groups.items()):
        if len(names)>1:
            pair = sorted(names)[:2]
            add("Connection", (word,pair), f"Compare {word} work",
                f"Tasks in {pair[0]} and {pair[1]} both mention {word}. Check for reusable work before duplicating it.")
            break
    recent = [m["content"] for m in messages[-30:] if m.get("role")=="user"
              and isinstance(m.get("content"),str)]
    for topic, pattern, tip in (
        ("performance",r"vram|memory usage|latency|performance|slow","Record a baseline before the next change and compare under the same workload."),
        ("animation",r"blender|animation|rigging|catwalk","Keep a short preview scene to check motion and contact after changes."),
        ("debugging",r"bug|crash|error|debug","Save a minimal reproduction and a regression test before the next fix.")):
        hits = sum(bool(re.search(r"\b("+pattern+r")\b",m,re.I)) for m in recent)
        if hits>=2:
            add("Conversation",topic,"A recurring topic: "+topic,f"{hits} recent requests mention this theme. {tip}")
    completed = [day(t.get("completed_at")) for t in tasks if t["status"]=="done"]
    hours = Counter()
    for t in tasks:
        if t["status"]=="done" and day(t["completed_at"]):
            hours[datetime.fromisoformat(t["completed_at"].replace("Z","+00:00")).astimezone().hour//6]+=1
    for slot, count in hours.most_common(1):
        if count>=3 and count>sum(hours.values())/2:
            add("Habit", slot, "Try a familiar focus window",
                f"{count} of {sum(hours.values())} completions were between {slot*6:02d}:00 and {slot*6+6:02d}:00 local time. Try scheduling a similar task then.")
    if tasks:
        for title, start in (("Today",today),("This week",today-timedelta(days=today.weekday()))):
            done=sum(bool(d and start<=d<=today) for d in completed)
            new=sum(bool(d and start<=d<=today) for d in map(lambda t:day(t["created_at"]),tasks))
            add("Summary",(title,str(start)),title+" · task recap · "+str(start),
                f"Since {start}: {new} created, {done} completed. Currently {len(opened)} open outside Insights, including {sum(t['status']=='blocked' for t in opened)} blocked.")
    return found


class Insights:
    def __init__(self, source):
        self.source = source
        self.path = source.data/"knowledge"/"insight-decisions.json"
        self.lock = asyncio.Lock()

    def decisions(self):
        return json.loads(self.path.read_bytes()) if self.path.exists() else {}

    def panel(self):
        source = self.source
        memory = getattr(source.bot,"short_memory",None)
        messages = memory.get_openai_messages() if memory else []
        tasks, lessons = source.tasks(),[r for r in source.lessons() if r["approval"]!="rejected"]
        items = observations(source,messages,tasks,lessons)
        items += generate(tasks,lessons,source.watch.discovery_panel()[0],
                         messages,datetime.now().astimezone().date())
        state = self.decisions()
        pending, saved = [], []
        for item in items:
            status = state.get(item["id"],"New")
            if status != "Dismissed":
                (pending if status=="New" else saved).append(dict(item,status=status))
        return dict(rows=pending, saved=saved)

    async def decide(self, key, action):
        async with self.lock:
            panel = await asyncio.to_thread(self.panel)
            item = next((x for x in panel["rows"]+panel["saved"] if x["id"]==key),None)
            if not item or action not in ("approve","dismiss","task"):
                return "Insight no longer available."
            state = self.decisions()
            status = {"approve":"Approved","dismiss":"Dismissed","task":"Task created"}[action]
            if item["status"]=="Task created" and action!="dismiss":
                return "Already converted."
            if action=="task":
                title = item["title"]
                if item["kind"] == "Discovery":
                    title = (title + " · " + item["detail"].split(" | ")[0])[:120]
                goal = "Reference only. "+item["detail"]+" ("+key+")"
                if not any(t.get("goal")==goal for t in self.source.tasks()):
                    result = await self.source.registry.execute_tool("create_task",dict(
                        title=title, project="Insights", goal=goal))
                    if result.status!="success" or result.message.startswith("Task already completed"):
                        return "Task not created. Check completed tasks, limits and rules."
            state[key]=status
            self.path.parent.mkdir(parents=True,exist_ok=True)
            atomic(self.path,json.dumps(state).encode())
            return status
