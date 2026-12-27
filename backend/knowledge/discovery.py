"""Local, read-only project observations. Never dispatch tools or prompt the model."""
import ctypes
import hashlib
import json
import os
import re
import time
from datetime import date
from pathlib import Path

from experience.store import SECRET
from resources.monitor import monitor
from rules.store import atomic
from .importer import safe

LIMIT = 2000
DAILY = 2
SKIP = {"node_modules", "appdata", "windows", "program files", "program files (x86)",
        "dist", "build", "target", "venv", "__pycache__", "vendor", "backups", "cache"}
PRIVATE = re.compile(r"(?i)medical|banking|passport|wallet|payroll|tax.return|confidential|private|[<>\x00-\x1f\u202a-\u202e\u2066-\u2069]")
MARKER = re.compile(r"(?im)^\s*(?:(?:#|//|[-*])\s*)?(?:TODO\b|FIXME\b|\[ \]\s+\S)")
CODE = {".py", ".js", ".jsx", ".ts", ".tsx", ".cs", ".rs", ".cpp", ".go"}
DOC = {".md", ".txt", ".rst"}
PROJECT = {"package.json", "pyproject.toml", "cargo.toml", "go.mod", "requirements.txt"}


def idle():
    """Require a minute without Windows input in addition to Lena's resource gate."""
    if os.name != "nt" or not monitor.can_run_background():
        return False
    info = (ctypes.c_uint32 * 2)(8, 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return False
    return ((ctypes.windll.kernel32.GetTickCount() - info[1]) & 0xffffffff) >= 60000


def key(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=True).encode()).hexdigest()


def load(path):
    if not path.exists():
        return dict(day="", count=0, seen=[], cards=[], status="Waiting for idle time")
    state = json.loads(path.read_bytes())
    if not (isinstance(state, dict) and isinstance(state.get("cards"), list)
            and isinstance(state.get("seen"), list) and type(state.get("count")) is int
            and isinstance(state.get("day"), str) and isinstance(state.get("status"), str)
            and all(isinstance(c, dict) and all(isinstance(c.get(k), str)
                    for k in ("id","folder","title","detail")) for c in state["cards"])):
        raise ValueError("Invalid discovery state")
    return state


def save(path, state):
    atomic(path, json.dumps(state, ensure_ascii=False, indent=2).encode())


def allowed(policy, path):
    if not safe(path) or PRIVATE.search(str(path)) or SECRET.search(path.name):
        return False
    for skill, tool in (("files", "list_directory" if path.is_dir() else "read_file"),
                        ("knowledge", "import_knowledge")):
        rule = policy.check("pre", skill, tool, {"path":str(path)})
        if rule and rule["action"] != "allow":
            return False
    return True


def has_marker(store, path, stamp, folder):
    # Reuse already indexed text only when the folder and file version match.
    with store.lock:
        rows = store.db.execute("""
            SELECT substr(c.text,1,2048) FROM watched w JOIN sources s ON s.path=w.path
            JOIN chunks c ON c.id=s.chunk
            WHERE w.active=1 AND w.path=? AND w.folder=? AND w.stamp=?
              AND c.flagged=0 AND c.status!='outdated'
            ORDER BY s.position LIMIT 32""", (str(path),folder,stamp)).fetchall()
    return any(MARKER.search(r[0]) for r in rows)


def scan(root, folder, store, policy, budget):
    projects = {}
    stack = [root]
    found = []
    def suggest(rank, kind, file, title, detail):
        relative = str(file.relative_to(root))
        found.append((rank, dict(id=key(folder,kind,relative.casefold()), folder=folder,
                                 title=title, detail=f"{root.name} / {relative} | {detail}")))
    while stack:
        if not idle():
            raise InterruptedError()
        current = stack.pop()
        if not allowed(policy, current) or not current.resolve().is_relative_to(root):
            continue
        with os.scandir(current) as entries:
            for entry in entries:
                if budget[0] <= 0:
                    return found, True
                budget[0] -= 1
                if budget[0] % 10 == 0 and not idle():
                    raise InterruptedError()
                path = Path(entry.path)
                if entry.name.startswith(".") or entry.name.casefold() in SKIP:
                    continue
                if not safe(path) or not path.resolve().is_relative_to(root):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    stack.append(path)
                    continue
                ext = path.suffix.casefold()
                manifest = path.name.casefold() in PROJECT
                if not manifest and ext not in CODE | DOC | {".blend"}:
                    continue
                if not entry.is_file(follow_symlinks=False) or not allowed(policy, path):
                    continue
                info = path.stat(follow_symlinks=False)
                if info.st_nlink != 1 or not info.st_size:
                    continue
                days = int((time.time()-info.st_mtime)/86400)
                project = projects.setdefault(current, {"code":[], "blend":[], "manifest":[], "tests":False})
                if ext == ".blend":
                    project["blend"].append(path)
                    if days >= 21:
                        suggest(2,"blend",path,"Revisit this Blender scene?",
                                f"Unchanged for {days} days. Check whether it still needs a render or export.")
                if manifest:
                    project["manifest"].append(path)
                if ext in CODE:
                    project["code"].append(path)
                    if "test" in path.stem.casefold():
                        project["tests"] = True
                if ext in DOC | {".py"} and has_marker(store,path,f"{info.st_size}:{info.st_mtime_ns}",folder):
                    suggest(0,"todo",path,"Review an open work marker",
                            "The index contains TODO, FIXME or an unchecked box. Check whether it still applies.")
    scripts = {}
    for group in projects.values():
        for code in group["code"]:
            scripts.setdefault(code.stem.casefold(), []).append(code)
    for directory, group in projects.items():
        if group["manifest"] and group["code"] and not group["tests"]:
            suggest(3,"tests",min(group["manifest"]),"Consider a smoke test",
                    "Source files and a project manifest share this folder. No test-named source here. Check subfolders first.")
        for scene in group["blend"]:
            matches = scripts.get(scene.stem.casefold(), [])
            match = matches[0] if len(matches)==1 else None
            if match:
                suggest(1,"pair",scene,"Possible companion script",
                        f"{match.relative_to(root)} shares the scene name. Check whether it documents a repeatable step.")
    return found, False


def publish(state, found, active, partial, today=None):
    day = today or date.today().isoformat()
    if day > state["day"]:
        state.update(day=day, count=0)
    current = {c["id"]:c for _,c in found}
    cards = [current[c["id"]] for c in state["cards"] if c["folder"] in active and c["id"] in current]
    seen = set(state["seen"])
    for _, card in sorted(found, key=lambda pair:(pair[0],pair[1]["id"])):
        if state["count"] >= DAILY or len(cards) >= 8:
            break
        if card["id"] in seen or card["folder"] not in active:
            continue
        cards.append(card)
        state["count"] += 1
        state["seen"].append(card["id"])
        seen.add(card["id"])
    state.update(cards=cards, seen=state["seen"][-4096:],
                 status=("Partial scan" if partial else "Checked") + time.strftime(" %Y-%m-%d %H:%M"))
