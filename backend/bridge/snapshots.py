"""Allow-listed projections of local state for Neural Core."""
import asyncio
import json
import sqlite3
import os
import psutil
from contextlib import closing
from pathlib import Path

from core.config import settings
from experience.store import active
from knowledge.watch import Watch, rows as folders
from resources.monitor import monitor
from skills.approval import approve
from . import model_catalog
from agent import profiles
from skills import addons, cards
from .insights import Insights
from . import decisions, signals, memories
from memory.catalog import classify, identity, metadata, source, updated
from .graph import Graph, clean, uid


def read(path, default):
    if not path.exists():
        return default
    return json.loads(path.read_bytes())


def card(kind, key, title, detail="", status="", **extra):
    return dict(id=uid(kind, key), kind=kind, title=clean(title), detail=clean(detail),
                status=clean(status), **extra)


def documents(data):
    file = data / "knowledge/knowledge.db"
    if not file.is_file():
        return [], 0
    suffix = "?mode=ro" if file.with_name("knowledge.db-wal").exists() else "?mode=ro&immutable=1"
    with closing(sqlite3.connect(file.resolve().as_uri()+suffix, uri=True, timeout=.4)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        tagged = db.execute("SELECT 1 FROM sqlite_master WHERE name='watched'").fetchone()
        tags = {r[0]:r[1] for r in db.execute("SELECT path,active FROM watched")} if tagged else {}
        count = db.execute("SELECT count(*) FROM chunks").fetchone()[0]
        # Include shared chunks and preserve historical sources after replacement.
        query = """WITH docs AS (
          SELECT s.path AS path,s.hash AS version,c.id,c.status,c.flagged,c.updated_at,c.text,c.supersedes FROM sources s JOIN chunks c ON s.chunk=c.id
          UNION ALL SELECT source_path,source_hash,id,status,flagged,updated_at,text,supersedes FROM chunks c
                    WHERE NOT EXISTS (SELECT 1 FROM sources s WHERE s.chunk=c.id))
          SELECT d.path, coalesce((SELECT hash FROM sources WHERE path=d.path LIMIT 1),max(d.version)) AS version, count(*) AS n, max(d.updated_at) AS updated,
            max(d.flagged) AS flagged, min(d.status='outdated') AS retired,
            max(d.status='assumed') AS assumed, max(substr(d.text,1,160)) AS keywords,
            max(old.source_path) AS prior FROM docs d LEFT JOIN chunks old ON d.supersedes=old.id
            GROUP BY d.path ORDER BY updated DESC,d.path"""
        items = []
        for row in db.execute(query):
            path = row["path"]
            status = ("outdated" if row["retired"] or tags.get(path)==0 else "flagged" if row["flagged"]
                      else "assumed" if row["assumed"] else "verified")
            tag = "Watched" if path in tags else "Imported"
            item = dict(type="document", key=path, version=row["version"], label=Path(path).name, source=path, origin=path,
                        status=status, flagged=bool(row["flagged"]), updated_at=row["updated"],
                        excerpt=f"{tag} / {row['n']} chunks / reference only", keywords=row["keywords"],
                        links=[("supersedes","document",row["prior"])] if row["prior"] else [])
            items.append(item)
        return items, count


def tail(path):
    if not path.exists():
        return []
    with path.open("rb") as file:
        file.seek(max(0, path.stat().st_size-65536))
        lines = file.read().splitlines()[-50:]
    result = []
    for line in reversed(lines):
        try:
            r = json.loads(line)
            result.append(card("audit", len(result), r["tool"], f"{r['action']} / {r['time']}", r["outcome"]))
        except (ValueError, KeyError, TypeError):
            continue
    return result


class Snapshots:
    def __init__(self, bot, registry, data=None):
        self.bot, self.registry = bot, registry
        self.data = Path(data or settings.DATA_DIR)
        self.watch = Watch(registry, self.data)
        self.graph = Graph()
        self.reviewing = False
        self.decision_lock = asyncio.Lock()
        self.insights = Insights(self)

    def stamp(self):
        paths = [settings.MEMORY_DIR/"long_term.json", *(self.data/p for p in (
            "knowledge/retention.json", "knowledge/knowledge.db", "knowledge/knowledge.db-wal", "tasks/tasks.json",
            "experience/experiences.json", "skills/outcomes.json", "skills/manifests"))]
        def signature(path):
            try:
                stat = path.stat()
                return stat.st_mtime_ns, stat.st_size, stat.st_ino
            except FileNotFoundError:
                return None
        return tuple(map(signature,paths)), tuple(self.registry.list_skills())

    def lessons(self):
        store = getattr(self.bot, "experiences", None)
        if not store:
            return []
        with store.lock:
            store.refresh()
            return [r for r in reversed(store.rows) if active(r)]

    def tasks(self):
        store = getattr(self.bot, "tasks", None)
        if not store:
            return []
        with store.lock:
            return sorted(store.rows, key=lambda r:r["updated_at"], reverse=True)

    def skills(self):
        outcomes = read(self.data/"skills/outcomes.json", {})
        for name in sorted(self.registry.list_skills()):
            skill = self.registry.get_skill(name)
            info = outcomes.get(name, {})
            m = getattr(skill,"manifest",{})
            good, bad = info.get("success",0), info.get("failure",0)
            tools = [t["function"]["name"] for t in skill.get_tools()][:50]
            required = m.get("required_tools", [])
            yield dict(type="skill", key=name, label=name, source="Custom" if m else "Built-in",
                       excerpt=f"v{m.get('version',skill.version)} / {good} succeeded / {bad} failed",
                       status="flagged" if info.get("review") else "verified", tools=tools,
                       links=[("uses","tool",t) for t in required])

    def records(self):
        notes = []
        saved = self.bot.long_memory.get_all()
        for r, flags in zip(reversed(saved), reversed(classify(saved))):
            if "Archived" in flags or "Private" in flags or memories.sensitive(r["content"]):
                continue
            meta = metadata(r)
            notes.append(dict(type="note",key=identity(r),label=r.get("category","Note"),
                              excerpt=r["content"],origin=meta.get("source_path"),source=source(r),
                              status="flagged" if flags else "assumed",
                              updated_at=updated(r),
                              links=[("same source","lesson",meta["experience"])] if "experience" in meta else []))
        lessons = [dict(type="lesson",key=r["id"],label=r["scope"],excerpt=r["improvement"] or r["correction"],
                        status="flagged" if r["flags"] else "verified",source=r["source"],updated_at=r["created_at"])
                   for r in self.lessons() if r["approval"]=="approved"]
        tasks = [dict(type="task",key=r["id"],label=r["title"],source=r["project"] or "Tasks",
                      status={"blocked":"flagged","done":"verified","cancelled":"outdated"}.get(r["status"],"assumed"),
                      updated_at=r["updated_at"],excerpt=r["goal"],
                      links=[("parent","task",r["parent_id"])] + [("depends on","task",dep) for dep in r["depends_on"]])
                 for r in self.tasks()]
        docs = documents(self.data)[0]
        info,_ = decisions.knowledge_rows(self.data,docs)
        visible = [d for d,r in zip(docs,info) if r["decision"]!="discard"]
        return dict(note=notes,document=visible,lesson=lessons,task=tasks,skill=list(self.skills()))

    def proposals(self):
        for path in sorted((self.data/"skills/proposals").glob("*.json"), reverse=True):
            if path.is_symlink():
                continue
            item = read(path,{})
            if item.get("status")=="pending":
                yield card("skill", path.stem, item.get("description","Workflow"), " / ".join(item.get("tools",[])), "pending")

    def resources(self):
        ram, gpu = monitor.sample()
        ready = monitor.can_run_background()
        reason = ("Ready" if ready else "Memory pressure" if monitor.pressure() else
                  "Active turn, voice or vision" if monitor.busy() else "Another Lena process is active")
        last = read(self.data/"evals/last_run.json",{})
        from skills.local_vision import status as vision_status
        return {"deck":cards.panel(self.bot),"manager":dict(profiles.panel(),vision=vision_status(self.registry)),"modelFolder":str(model_catalog.ROOT),
                "managedModel":os.getenv("LENA_MANAGED_MODEL") == "1",
                "modelNotice":os.getenv("LENA_MODEL_NOTICE",""),
                "modelVision":bool(getattr(self.bot, "server_props", {}).get("modalities", {}).get("vision")),
                "models":model_catalog.describe(getattr(self.bot,"model_file",getattr(self.bot,"model",settings.LLM_MODEL)), gpu[2] if gpu else 0),
                "ram_total":psutil.virtual_memory().total // (1024**2),
                "rows":[card("metric",1,"Available RAM",f"{ram:,} MiB"),
                        card("metric",2,"Available VRAM",f"{gpu[1]:,} / {gpu[2]:,} MiB" if gpu else "Unavailable"),
                        card("metric",3,"Background jobs",reason,"ready" if ready else "paused"),
                        card("metric",4,"Estimated context",f"{getattr(self.bot,'context_estimate',0):,} / {settings.LLM_CONTEXT_TOKENS:,} tokens"),
                        card("metric",5,"Last regression run",last.get("time","No recorded run"),
                             f"{last.get('passed',0)} / {last.get('total',0)}" if last else "")]}

    def panel(self, name):
        if name=="resources":
            return self.resources()
        if name=="memory":
            return memories.library(self.bot.long_memory)
        if name=="tasks":
            store = getattr(self.bot, "tasks", None)
            ready = store.select(ready=True) if store else []
            return {"next_title":clean(ready[0]["title"]) if ready else "",
                    "rows":[card("task",r["id"],r["title"],"; ".join(r["blockers"]) or r["goal"],r["status"])
                            for r in self.tasks()[:50]]}
        if name=="folders":
            ideas, status = self.watch.discovery_panel()
            return {"rows":[card("folder",r["id"],r["path"],f"{r['count']} files / {r['last_sync'] or 'Not synced'}",
                                 r["state"], discovery=r.get("discovery") is True)
                            for r in folders(self.watch.config)],
                    "ideas":[card("idea",c["id"],c["title"],c["detail"],"Suggestion") for c in ideas],
                    "discoveryStatus":status}
        if name=="skills":
            learned = self.registry.get_skill("procedures")
            rows = [card("workflow",r["name"],r["name"],r["steps"],"learned") for r in learned.items()] if learned else []
            return {"rows":rows+[card("skill",r["key"],r["label"],r["excerpt"]+" / "+", ".join(r["tools"]),r["status"])
                            for r in list(self.skills())[:50]], "proposals":list(self.proposals())[:50]}
        if name=="lessons":
            return {"rows":[card("lesson",r["id"],r["improvement"] or r["correction"] or r["action"],
                                 " · ".join(x for x in [r["scope"],r["task"],r["error"],r["outcome"],r["correction"],*r["flags"]] if x),r["approval"]) for r in self.lessons()[:50]]}
        if name=="rules":
            rules = self.registry.rules.snapshot()[1]
            suggestions = signals.recommendations(self,rules)
            return {"suggestions":[{k:v for k,v in r.items() if k!="draft"} for r in suggestions],
                    "active":sum(1 for r in rules if r["status"]=="active" and r["enabled"]),
                    "pending":sum(1 for r in rules if r["status"]=="pending"),
                    "rows":[card("rule",r["id"],r["name"],f"{r['action']} / {r['scope']} / {r.get('match',{})} / {r.get('message','')}",
                                 "disabled" if r["status"]=="active" and not r["enabled"] else r["status"])
                            for r in reversed(rules[-50:])],
                    "audit":tail(self.data/"rules/audit.jsonl")}
        if name=="knowledge":
            docs,count = documents(self.data)
            rows,auto = decisions.knowledge_rows(self.data,docs)
            return {"rows":rows,"auto":auto,"assumedId":decisions.group_id(rows),
                    "counts":dict(sources=len(docs),chunks=count,flagged=sum(r["flagged"] for r in docs)),
                    "folders":self.panel("folders")["rows"]}
        if name=="overview":
            from itertools import zip_longest
            groups = [[r for r in self.panel(key)["rows"] if not r.get("decision") and r["status"] in ("pending","outdated","flagged")]
                      for key in ("lessons","rules","knowledge")]
            groups.append(list(self.proposals())[:50])
            for group in groups:
                for row in group:
                    row["advice"] = {
                        "rule":"Activate only if the scope and matching tools are correct. Activation runs regression checks. Reject removes the pending draft.",
                        "lesson":"Keep useful corrections as workflow guidance. This will not change permissions or create a rule.",
                        "skill":"Save this sequence as a reusable workflow if you repeat it. Each tool still requires its normal checks.",
                        "knowledge":"This source is "+row["status"]+". Exclude it unless you have checked the original. Keeping it does not verify it."
                    }[row["kind"]]
            return {"rows":[r for batch in zip_longest(*groups) for r in batch if r][:50]}
        raise ValueError("Unknown panel")

    async def handle(self, data, send):
        msg = data.get("type","")
        if not isinstance(msg, str):
            return
        if msg == "globe.result":
            from skills.globe import acknowledge
            acknowledge(data)
            return
        name = msg.removeprefix("get_")
        try:
            if msg in ("memory_change", "get_memory"):
                name = "memory"
                async with self.decision_lock:
                    feedback = {"request": clean(data.get("request"), 48)}
                    if msg == "memory_change":
                        try:
                            feedback["notice"] = await asyncio.to_thread(memories.change, self.bot.long_memory, data)
                        except ValueError as exc:
                            feedback["error"] = str(exc)
                        except (RuntimeError, OSError):
                            feedback["error"] = "Unable to save. Refresh and check the memory file."
                    payload = await asyncio.to_thread(self.panel, name)
                    await send(dict(type=name, payload={**payload, **feedback}))
                return
            if msg=="get_evidence":
                await send(getattr(self.bot,"latest_evidence",dict(type="evidence",memories=[],receipts=[])))
                return
            if msg=="rule_suggestion":
                name="rules"
                async with self.decision_lock:
                    notice=await signals.choose(self,data.get("id"),data.get("choice"))
                payload=await asyncio.to_thread(self.panel,name)
                payload["notice"]=notice
                await send(dict(type="overview",payload=await asyncio.to_thread(self.panel,"overview")))
            elif msg=="review_decision":
                name = "knowledge" if data.get("kind")=="knowledge" else "overview"
                async with self.decision_lock:
                    notice = await decisions.decide(self,data.get("id"),data.get("kind"),data.get("choice"))
                for panel in ("knowledge","overview","lessons","skills","rules"):
                    result = await asyncio.to_thread(self.panel,panel)
                    if panel in ("overview",name):
                        result["notice"] = notice
                    await send(dict(type=panel,payload=result))
                return
            elif msg in ("get_insights","insight_decision"):
                name = "insights"
                notice = ""
                if msg=="insight_decision":
                    notice = await self.insights.decide(data.get("id"),data.get("action"))
                    if notice=="Task created":
                        await send(dict(type="tasks",payload=await asyncio.to_thread(self.panel,"tasks")))
                payload = await asyncio.to_thread(self.insights.panel)
                payload["notice"] = notice
            elif msg in ("card_design","card_import","card_control"):
                name="resources"
                try:
                    if msg=="card_import":
                        async with self.decision_lock:
                            notice=await cards.propose(self.bot,None,manifest=data.get("manifest",{}))
                    elif msg=="card_design":
                        async with self.bot._turn_lock:
                            notice=await cards.propose(self.bot,data.get("brief"))
                    else:
                        await asyncio.to_thread(cards.update,data.get("id"),data.get("action"),data.get("index"))
                        notice=""
                except (ValueError,OSError) as exc:
                    notice=str(exc)[:120]
                payload=await asyncio.to_thread(self.resources)
                payload["cardNotice"]=notice
            elif msg in ("profile_change","manage_addon"):
                name = "resources"
                async with self.decision_lock:
                    try:
                        if msg == "profile_change":
                            before = profiles.preferences()
                            if data.get("routes",{}) != before["routes"] and not await approve(
                                    self,"profile_change",{"routes":data.get("routes"),"models":model_catalog.catalog()},
                                    warning="Allow automatic local model changes for these categories until cleared."):
                                notice = "Assignment cancelled."
                            else:
                                await asyncio.to_thread(profiles.save,data)
                                notice = "Preferences saved for desktop and phone."
                        else:
                            action = data.get("action")
                            key = data.get("id")
                            url = str(data.get("url",""))[:512]
                            if action=="install":
                                addons.source(url)
                                details = {"url":url,"action":"Download Markdown only, disabled"}
                            else:
                                row = await asyncio.to_thread(addons.load,key)
                                details = dict(action=action,repo=row["repo"],revision=row["rev"],kind=row["kind"])
                            if action=="adapt":
                                from skills.adaptation import adapt
                                notice=await adapt(self,self.registry,key,data.get("hash"))
                            elif action not in ("stop","disable") and not await approve(
                                    self,"manage_addon",details,warning="Third-party content. Open starts an external app with local user privileges."):
                                notice = "Cancelled."
                            elif action=="install":
                                notice = await asyncio.to_thread(addons.install,url)
                            else:
                                notice = await asyncio.to_thread(addons.change,action,key,data.get("hash"))
                                if action=="enable" and row["kind"]=="Reference" and not row.get("recipe"):
                                    from skills.adaptation import adapt
                                    notice+=" "+await adapt(self,self.registry,key,row["hash"])
                                if action=="open":
                                    await send(dict(type="card.open",id=key))
                    except (ValueError,OSError,KeyError) as exc:
                        notice = str(exc)[:180] if type(exc) is ValueError else "Check the source, installation or port and try again."
                    payload = await asyncio.to_thread(self.resources)
                    payload["notice"] = notice
            elif msg=="switch_model":
                name = "resources"
                payload = await asyncio.to_thread(self.resources)
                target = next(r for r in payload["models"] if r["id"] == data.get("id") and not r["active"])
                if monitor.busy() or getattr(self, "switching", False):
                    payload["notice"] = "Wait for the current activity to finish."
                else:
                    self.switching = True
                    try:
                        ok = await approve(self, "switch_model", {"model":target["title"], "profile":target["detail"]},
                            warning="Only load trusted models. Keep the session and test local routing. If loading or checks fail, restore the current model.")
                        if ok and not monitor.busy():
                            async with self.bot._turn_lock:
                                notice = await profiles.switch_live(self.bot,target["id"])
                            payload = await asyncio.to_thread(self.resources)
                            payload["notice"] = notice
                        else:
                            payload["notice"] = "Switch cancelled or Lena is busy."
                    finally:
                        self.switching = False
            elif msg=="get_brain_snapshot":
                payload = await asyncio.to_thread(self.bot.get_brain_snapshot)
            elif msg in ("get_graph","refresh_graph","get_file_tree"):
                payload = await asyncio.to_thread(self.graph.read,self,msg=="refresh_graph" or bool(data.get("refresh")))
                if msg=="get_file_tree":
                    legacy = await asyncio.to_thread(self.bot.get_brain_snapshot)
                    await send(dict(type="brain_snapshot",payload={**legacy,**payload}))
                name="graph"
            elif msg in ("enable_discovery","disable_discovery","dismiss_discovery"):
                name = "folders"
                if msg == "dismiss_discovery":
                    cards, _ = await asyncio.to_thread(self.watch.discovery_panel)
                    key = next(c["id"] for c in cards if uid("idea",c["id"]) == data.get("id"))
                    notice = await self.watch.dismiss(key)
                else:
                    items = await asyncio.to_thread(folders,self.watch.config)
                    key = next(i["id"] for i in items if uid("folder",i["id"]) == data.get("id"))
                    notice = await self.watch.change(msg.split("_")[0],key)
                payload = await asyncio.to_thread(self.panel,name)
                payload["notice"] = notice
            elif msg in ("add_watched_folder","remove_watched_folder"):
                key = None
                if msg.startswith("remove"):
                    items = await asyncio.to_thread(folders,self.watch.config)
                    key = next((i["id"] for i in items if uid("folder",i["id"])==data.get("id")),None)
                notice = await self.watch.change("remove" if msg.startswith("remove") else "add",key)
                name="folders"
                payload = await asyncio.to_thread(self.panel,name)
                payload["notice"]=notice
            elif msg=="request_review":
                if self.reviewing:
                    return
                self.reviewing=True
                try:
                    overview = await asyncio.to_thread(self.panel,"overview")
                    selected = next((r for r in overview["rows"] if r["kind"]==data.get("kind") and r["id"]==data.get("id")),None)
                    if not selected:
                        raise ValueError("Item unavailable")
                    await approve(self,"local_core_review",selected)
                    name,payload="overview",overview
                finally:
                    self.reviewing=False
            elif msg.startswith("get_") and name in ("overview","memory","tasks","lessons","rules","knowledge","skills","resources","folders"):
                payload = await asyncio.to_thread(self.panel,name)
            else:
                return
            await send({"type":name,"payload":payload})
        except Exception:
            if msg in ("add_watched_folder","remove_watched_folder"):
                name="folders"
            elif msg=="request_review":
                name="overview"
            elif msg in ("get_file_tree","refresh_graph"):
                name="graph"
            await send(dict(type=name,payload={"error":"Unable to complete this request. Check the local folder or selection."}))
