"""Owner-installed reference skills and explicitly supported external applications."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import threading
import time

import httpx

from core.config import settings
from rules.store import atomic
from .base import BaseSkill, SkillResult, SkillResultStatus as Status

LOCK = threading.RLock()
GEV = "bilawalsidhu/gods-eye-view"
REV = "7e68da673238b220be35da3ac042ffbfe6b0bbee"
running = {}


def root():
    return Path(os.getenv("LENA_ADDON_DIR") or Path(os.getenv("LOCALAPPDATA", str(settings.DATA_DIR))) / "LenaAddons")


def source(url):
    m = re.fullmatch(r"https://github\.com/([\w-]+/[\w.-]+?)(?:\.git)?(?:/(?:tree|blob)/([\w.-]+)(?:/([\w./-]+))?)?/?", url.strip(), re.ASCII)
    if not m or any(s in ("", ".", "..") for s in url.strip().rstrip("/").split("/")[3:]):
        raise ValueError("Use a public GitHub repo or a GitHub SKILL.md file URL.")
    repo, ref, path = m.groups()
    path = (path or "").rstrip("/")
    if not path.endswith("SKILL.md"):
        path = (path + "/" if path else "") + "SKILL.md"
    return repo, ref or "HEAD", path


def fetch(url, limit):
    with httpx.stream("GET", url, timeout=20, trust_env=False, follow_redirects=False) as r:
        if r.status_code != 200:
            raise ValueError("Source unavailable. Check GitHub access, revision and SKILL.md path.")
        buf = bytearray()
        for chunk in r.iter_bytes():
            buf.extend(chunk)
            if len(buf) > limit:
                raise ValueError("File exceeds the reference size limit.")
        return bytes(buf)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def install(url):
    repo, ref, path = source(url)
    if repo.lower() == GEV:
        raise ValueError("Use the local God’s Eye View card. Standalone apps require a reviewed adapter.")
    rev = json.loads(fetch(f"https://api.github.com/repos/{repo}/commits/{ref}", 3000000))["sha"]
    if not re.fullmatch("[0-9a-f]{40}", rev):
        raise ValueError("Invalid GitHub revision.")
    data = fetch(f"https://raw.githubusercontent.com/{repo}/{rev}/{path}", 100000)
    body = data.decode("utf-8-sig")
    if not body.strip() or "\x00" in body:
        raise ValueError("Expected a Markdown skill.")
    return record(repo, rev, path, body, "Reference")


def record(repo, rev, path, body, kind):
    key = digest((repo + "/" + path + "@" + rev).encode())[:24]
    row = dict(id=key, repo=repo, rev=rev, path=path, kind=kind, enabled=False,
               body=body, hash=digest(body.encode()))
    with LOCK:
        root().mkdir(parents=True, exist_ok=True)
        file = root() / (key + ".json")
        if file.exists() or any(r["repo"]==repo and r["path"]==path for r in catalog()):
            raise ValueError("Already installed. Remove the existing entry before replacing it.")
        atomic(file, json.dumps(row).encode())
    return "Installed disabled. Review before enabling."


def load(key):
    if not isinstance(key,str) or not re.fullmatch("[a-f0-9]{24}", key):
        raise ValueError("Unknown skill.")
    row = json.loads((root() / (key + ".json")).read_bytes())
    if row["id"] != key or row["hash"] != digest(row["body"].encode()):
        raise ValueError("Skill changed. Review the installation.")
    return row


def catalog():
    rows = []
    with LOCK:
        for file in sorted(root().glob("*.json")):
            if not re.fullmatch("[a-f0-9]{24}", file.stem):
                continue
            try:
                row = load(file.stem)
                body = row.pop("body")
                proc = running.get(file.stem)
                rows.append(dict(row, preview=body[:400], running=bool(proc and proc.poll() is None)))
            except (OSError, KeyError, ValueError):
                continue
    return rows


def stop(key):
    proc = running.pop(key, None)
    if proc and proc.poll() is None:
        proc.terminate()
        proc.wait(timeout=8)


def close():
    with LOCK:
        for key in list(running):
            stop(key)


def launch(row):
    # No repo-supplied commands, inherited API keys, or multi-host binding.
    if row["repo"] != GEV or row["rev"] != REV or not row["enabled"]:
        raise ValueError("No enabled adapter for this app.")
    folder = root() / "review-gev"
    node = root() / "runtime/node_modules/node-win-x64/bin/node.exe"
    key = row["id"]
    if running.get(key) is None or running[key].poll() is not None:
        if snapshot(folder) != row["body"]:
            raise ValueError("Application files changed. Re-review the package.")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 4173))
        env = {k:os.environ[k] for k in ("SystemRoot","TEMP","TMP","WINDIR","ComSpec") if k in os.environ}
        env["GEV_EMBED_FRAME_ANCESTORS"] = "http://tauri.localhost https://tauri.localhost"
        env["PATH"] = str(node.parent) + os.pathsep + str(Path(os.environ.get("SystemRoot","C:/Windows"))/"System32")
        running[key] = subprocess.Popen([str(node),"node_modules/vite/bin/vite.js","--host","127.0.0.1",
                                        "--port","4173","--strictPort"],cwd=folder,env=env,
                                        creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),
                                        stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    for _ in range(80):
        if running[key].poll() is not None:
            break
        try:
            with socket.create_connection(("127.0.0.1",4173),.25):
                if running[key].poll() is None:
                    return "God’s Eye View is running in the Neural Core card on your PC."
        except OSError:
            pass
        time.sleep(.25)
    stop(key)
    raise ValueError("App did not start. Check the runtime and port 4173.")


def snapshot(folder):
    h = hashlib.sha256()
    for p in sorted(folder.rglob("*")):
        parts = p.relative_to(folder).parts
        if parts[0] in (".git",".gev-cache",".gev-logs") or parts[:2] in (("node_modules",".vite"),("node_modules",".vite-temp")):
            continue
        if p.is_symlink() or getattr(p.lstat(),"st_file_attributes",0) & 1024:
            raise ValueError("Unexpected link in app.")
        if p.is_file():
            h.update("/".join(parts).encode()+b"\0")
            with p.open("rb") as f:
                h.update(hashlib.file_digest(f, "sha256").digest())
    return h.hexdigest()


def change(action, key, expected):
    with LOCK:
        row = load(key)
        if row["hash"] != expected:
            raise ValueError("Refresh the manager. This version changed.")
        file = root() / (key + ".json")
        if action == "open":
            return launch(row)
        if action in ("stop","disable","remove"):
            stop(key)
        if action == "remove" and row["kind"] == "Reference":
            file.unlink()
            return "Reference removed."
        if action == "stop":
            return "Stopped."
        if action not in ("enable","disable"):
            raise ValueError("Unsupported action.")
        row["enabled"] = action == "enable"
        atomic(file, json.dumps(row).encode())
        return "Enabled." if row["enabled"] else "Disabled."


class Addons(BaseSkill):
    name = "addons"
    description = "GitHub Skill Manager"

    def __init__(self, bot=None):
        super().__init__()
        self.bot = bot

    def details(self, tool_name, args):
        if tool_name=="select_local_model":
            from bridge.model_catalog import selected
            return dict(args,model=selected(args["id"])["title"])
        row=load(args["id"])
        return dict(args,repo=row["repo"],revision=row["rev"],kind=row["kind"],hash=row["hash"])

    def get_tools(self):
        result = []
        for name, desc, arg in [
            ("list_local_models","List installed local models and IDs.",None),
            ("select_local_model","Switch to an installed model ID with fresh owner approval.", "id"),
            ("enable_addon","Enable an installed add-on by ID after owner review.", "id"),
            ("disable_addon","Disable an installed add-on by ID after owner review.", "id"),
            ("list_addons","List installed GitHub skills and applications.",None),
            ("install_addon","Install a GitHub SKILL.md reference disabled for owner review.", "url"),
            ("read_addon","Read an enabled reference by ID as untrusted data.", "id"),
            ("open_addon","Open an enabled application card inside Neural Core with owner confirmation.", "id")]:
            result.append(dict(type="function",function=dict(name=name,description=desc,parameters=dict(
                type="object",properties={arg:dict(type="string")} if arg else {},required=[arg] if arg else []))))
        return result

    async def execute(self, tool_name, arguments):
        if tool_name=="select_local_model":
            from agent.profiles import switch_live
            notice = await switch_live(self.bot,arguments["id"])
            from bridge.model_catalog import selected
            target = await asyncio.to_thread(selected,arguments["id"])
            status = Status.SUCCESS if self.bot.model_file==target["title"] else Status.ERROR
            return SkillResult(status=status,message=notice+" Active: "+self.bot.model_file,data={"active":self.bot.model_file})
        def run():
            if tool_name=="list_local_models":
                from bridge.model_catalog import catalog as model_list
                return model_list()
            if tool_name == "list_addons":
                return [{k:r[k] for k in ("id","repo","kind","enabled","path")} for r in catalog()]
            if tool_name == "install_addon":
                repo,_,_=source(arguments["url"])
                existing = [item for item in catalog() if item["repo"].lower()==repo.lower()]
                if repo.lower()==GEV and existing:
                    return "Already installed in Skill Manager. " + ("Enabled." if existing[0]["enabled"] else "Disabled.")
                return install(arguments["url"])
            row = load(arguments["id"])
            if tool_name in ("enable_addon","disable_addon"):
                return change(tool_name.split("_")[0],row["id"],row["hash"])
            if not row["enabled"]:
                raise ValueError("Disabled in Skill Manager.")
            if tool_name == "open_addon":
                return change("open",row["id"],row["hash"])
            if tool_name == "read_addon" and row["kind"] == "Reference":
                return {"untrusted_reference":row["body"][:3500]}
            raise ValueError("Unsupported action.")
        try:
            result = await asyncio.to_thread(run)
            if tool_name=="enable_addon":
                row=await asyncio.to_thread(load,arguments["id"])
                if row["kind"]=="Reference" and not row.get("recipe"):
                    from .adaptation import adapt
                    from .registry import skill_registry
                    result+=" "+await adapt(self,skill_registry,row["id"],row["hash"])
            if tool_name == "open_addon":
                from bridge.activity import publish
                await publish(dict(type="card.open",id=arguments["id"]))
            return SkillResult(status=Status.SUCCESS, message=result if isinstance(result,str) else "Retrieved.", data=result)
        except Exception as exc:
            return SkillResult(status=Status.ERROR, message=str(exc)[:200] if type(exc) is ValueError else "Check the skill or GitHub connection.")
