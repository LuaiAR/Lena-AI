"""Local consent and bounded, idle-only document indexing."""
import asyncio
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

if __name__ == "__main__":
    import tkinter as tk
    from tkinter import filedialog
    window = tk.Tk()
    window.withdraw()
    window.attributes("-topmost", True)
    choice = filedialog.askdirectory(parent=window, title="Choose a folder for Lena", mustexist=True)
    window.destroy()
    sys.stdout.buffer.write(json.dumps(choice).encode("ascii"))
    sys.exit(0)

from loguru import logger
from core.config import settings
from resources.monitor import monitor
from rules.store import atomic, now
from skills.approval import approve
from skills.base import SkillResult, SkillResultStatus
from .importer import safe, extract, PLAIN, LIMIT
from .store import digest
from . import discovery

MAX_FILES = 2000
MAX_FOLDERS = 10


def pick():
    try:
        proc = subprocess.run([sys.executable, "-I", "-B", str(Path(__file__).resolve())],
                              capture_output=True, check=True, timeout=150,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return json.loads(proc.stdout)
    except (ValueError, OSError, subprocess.SubprocessError):
        return ""


def validate(folder):
    path = Path(folder).absolute()
    if (not folder or str(path).startswith(("\\\\", "//")) or path == path.parent
            or any(p.casefold() in {"appdata", "windows", "program files", "program files (x86)",
                                    "node_modules", ".venv", ".git"} for p in path.parts)
            or path == Path.home().resolve() or not safe(path) or not path.is_dir()):
        raise ValueError("Choose a non-sensitive document folder")
    path = path.resolve(strict=True)
    for key in ("WINDIR", "ProgramFiles", "ProgramFiles(x86)", "APPDATA", "LOCALAPPDATA"):
        if os.getenv(key) and path.is_relative_to(Path(os.environ[key]).resolve()):
            raise ValueError("System directory refused")
    if settings.DATA_DIR.resolve().is_relative_to(path) or path.is_relative_to(settings.DATA_DIR.resolve()):
        raise ValueError("Lena data directory refused")
    return path


def candidates(root):
    allowed = set(PLAIN)
    if importlib.util.find_spec("docx"):
        allowed.add(".docx")
    if any(importlib.util.find_spec(m) for m in ("pypdf", "PyPDF2")):
        allowed.add(".pdf")
    def fail(exc):
        raise exc
    for folder, dirs, names in os.walk(root, onerror=fail):
        if not monitor.can_run_background():
            raise InterruptedError()
        dirs[:] = sorted(name for name in dirs if name.casefold() not in {
            "node_modules", ".git", ".venv", "appdata", "windows", "program files", "program files (x86)"
        } and safe(Path(folder) / name))
        for name in sorted(names):
            file = Path(folder) / name
            if file.suffix.casefold() in allowed and safe(file) and file.is_file():
                info = file.stat()
                if info.st_size <= LIMIT and info.st_nlink == 1:
                    yield file, f"{info.st_size}:{info.st_mtime_ns}"


def rows(path):
    if not path.exists():
        return []
    items = json.loads(path.read_bytes())
    if not isinstance(items, list) or len(items) > MAX_FOLDERS or not all(
            isinstance(i, dict) and isinstance(i.get("path"), str) and i.get("id") for i in items):
        raise ValueError("Invalid watched folder configuration")
    return items


class Watch:
    def __init__(self, registry, data):
        self.registry = registry
        self.config = Path(data) / "knowledge/watched_folders.json"
        self.ideas = self.config.with_name("discovery.json")
        self.lock = asyncio.Lock()
        self.reviewing = False
        self.wake = asyncio.Event()

    def discovery_panel(self):
        items = rows(self.config)
        enabled = {item["id"] for item in items if item.get("discovery") is True}
        if not enabled:
            return [], "Off"
        state = discovery.load(self.ideas)
        return [card for card in state["cards"] if card["folder"] in enabled], state["status"]

    async def dismiss(self, key):
        async with self.lock:
            state = await asyncio.to_thread(discovery.load, self.ideas)
            if not any(c["id"] == key for c in state["cards"]):
                raise ValueError("Unknown suggestion")
            state["cards"] = [c for c in state["cards"] if c["id"] != key]
            await asyncio.to_thread(discovery.save, self.ideas, state)
            return "Suggestion dismissed"

    def discover(self):
        items = [item for item in rows(self.config) if item.get("discovery") is True]
        if not items:
            return True
        if not discovery.idle():
            return False
        store = self.database()
        state = discovery.load(self.ideas)
        found = []
        partial = False
        for item in items:
            try:
                root = validate(item["path"])
                hits, limited = discovery.scan(root, item["id"], store, self.registry.rules,
                                               [discovery.LIMIT // len(items)])
                found.extend(hits)
                partial |= limited
            except InterruptedError:
                return False
            except (ValueError, OSError):
                partial = True
        if not discovery.idle():
            return False
        discovery.publish(state, found, {i["id"] for i in items}, partial)
        discovery.save(self.ideas, state)
        return True

    def save(self, items):
        self.config.parent.mkdir(parents=True, exist_ok=True)
        atomic(self.config, json.dumps(items, indent=2).encode())

    def database(self):
        store = self.registry.get_skill("knowledge").get_store()
        if store.recovered:
            raise ValueError("Knowledge read-only")
        with store.lock, store.db:
            store.db.execute("""CREATE TABLE IF NOT EXISTS watched(
                path TEXT PRIMARY KEY, folder TEXT, stamp TEXT, source TEXT DEFAULT 'watched',
                active INTEGER DEFAULT 1)""")
        return store

    async def change(self, action, key=None):
        if self.reviewing:
            return "Review already open"
        self.reviewing = True
        try:
            items = await asyncio.to_thread(rows, self.config)
            if action == "add":
                if len(items) >= MAX_FOLDERS:
                    raise ValueError("Folder limit reached")
                selected = await asyncio.to_thread(pick)
                if not selected:
                    return "Cancelled"
                path = await asyncio.to_thread(validate, selected)
                if any(path.is_relative_to(Path(i["path"])) or Path(i["path"]).is_relative_to(path) for i in items):
                    raise ValueError("Already watched")
                item = dict(id=uuid4().hex, path=str(path), state="Waiting", count=0, last_sync=None)
            else:
                item = next((i for i in items if i["id"] == key), None)
                if not item:
                    raise ValueError("Unknown folder")
            effect = ("Allow recurring local indexing of supported files and subfolders until removed."
                      if action == "add" else "Stop indexing and mark indexed documents outdated.")
            if action == "enable":
                effect = ("Enable Proactive Discovery for this watched folder and subfolders. While idle, "
                          "check local project filenames, dates and indexed work markers. Show up to two "
                          "new suggestions daily in Neural Core. No file edits, code execution or uploads.")
            elif action == "disable":
                effect = "Stop discovery and remove this folder's suggestions. Keep document indexing."
            elif action not in ("add", "remove"):
                raise ValueError("Unknown action")
            if not await approve(self, action + "_watched_folder", {"path": item["path"], "effect": effect}):
                return "Cancelled"
            async with self.lock:
                current = await asyncio.to_thread(rows, self.config)
                if [(r["id"], r["path"]) for r in current] != [(r["id"], r["path"]) for r in items]:
                    raise ValueError("Folder list changed")
                if action == "add":
                    await asyncio.to_thread(validate, item["path"])
                    current.append(item)
                elif action in ("enable", "disable"):
                    target = next(i for i in current if i["id"] == key)
                    if action == "enable":
                        await asyncio.to_thread(validate, target["path"])
                    target["discovery"] = action == "enable"
                else:
                    await asyncio.to_thread(self.retire, self.database, key, set())
                    current = [i for i in current if i["id"] != key]
                await asyncio.to_thread(self.save, current)
                if action in ("disable", "remove") and self.ideas.exists():
                    state = await asyncio.to_thread(discovery.load, self.ideas)
                    state["cards"] = [c for c in state["cards"] if c["folder"] != key]
                    await asyncio.to_thread(discovery.save, self.ideas, state)
                if action in ("enable", "disable"):
                    if action == "enable":
                        self.wake.set()
                    return "Discovery enabled. Waiting for idle time." if action == "enable" else "Discovery disabled"
            return "Folder added" if action == "add" else "Folder removed"
        finally:
            self.reviewing = False

    @staticmethod
    def retire(get_store, key, present):
        store = get_store()
        with store.lock, store.db:
            db = store.db
            for (path,) in db.execute("SELECT path FROM watched WHERE folder=? AND active=1", (key,)).fetchall():
                if path in present:
                    continue
                db.execute("UPDATE watched SET active=0 WHERE path=?", (path,))
                db.execute("""UPDATE chunks SET status='outdated',updated_at=?
                    WHERE id IN (SELECT chunk FROM sources WHERE path=?)
                    AND NOT EXISTS (SELECT 1 FROM sources s LEFT JOIN watched w ON w.path=s.path
                                    WHERE s.chunk=chunks.id AND coalesce(w.active,1)=1)""", (now(), path))

    def process(self, store, item, file, stamp):
        if not monitor.can_run_background():
            raise InterruptedError()
        path = str(file)
        with store.lock:
            old = store.db.execute("SELECT stamp,active FROM watched WHERE path=?", (path,)).fetchone()
        if old and old[0] == stamp and old[1]:
            return "unchanged"
        policy = self.registry.rules
        args = {"path": path}
        pre = policy.check("pre", "knowledge", "import_knowledge", args)
        if pre and pre["action"] != "allow":
            # A background job cannot dismiss a warning or grant new approval.
            policy.audit("import_knowledge", args, pre, "deferred")
            return "restricted"
        if not safe(file) or not file.resolve().is_relative_to(Path(item["path"])) or file.stat().st_nlink != 1:
            return "restricted"
        with file.open("rb") as stream:
            blob = stream.read(LIMIT + 1)
        if len(blob) > LIMIT:
            return "restricted"
        text = extract(file.suffix.casefold(), blob)
        if not monitor.can_run_background():
            raise InterruptedError()
        with store.lock:
            store.ingest(file, digest(blob), text)
            with store.db:
                if old and not old[1]:
                    store.db.execute("""UPDATE chunks SET status='assumed',updated_at=?
                                     WHERE status='outdated' AND id IN (SELECT chunk FROM sources WHERE path=?)""",
                                     (now(), path))
                store.db.execute("INSERT OR REPLACE INTO watched(path,folder,stamp) VALUES(?,?,?)",
                                 (path, item["id"], stamp))
        result = SkillResult(status=SkillResultStatus.SUCCESS, message="Watched import")
        post = policy.check("post", "knowledge", "import_knowledge", args, result)
        if post:
            policy.audit("import_knowledge", args, post, "success", "post")
        return "imported"

    async def sync(self):
        if not await asyncio.to_thread(monitor.can_run_background) or self.lock.locked():
            return False
        async with self.lock:
            items = await asyncio.to_thread(rows, self.config)
            if not items:
                return True
            store = await asyncio.to_thread(self.database)
            imported = 0
            try:
                remaining = MAX_FILES
                for item in items:
                    try:
                        folder = await asyncio.to_thread(validate, item["path"])
                        iterator = candidates(folder)
                        present, restricted = set(), 0
                        while remaining:
                            entry = await asyncio.to_thread(next, iterator, None)
                            if entry is None:
                                break
                            file, stamp = entry
                            present.add(str(file))
                            remaining -= 1
                            try:
                                state = await asyncio.to_thread(self.process, store, item, file, stamp)
                                restricted += int(state == "restricted")
                                imported += int(state == "imported")
                            except InterruptedError:
                                raise
                            except Exception:
                                restricted += 1
                            if len(present) % 10 == 0:
                                await asyncio.sleep(.05)
                        capped = not remaining and await asyncio.to_thread(next, iterator, None) is not None
                        if not capped:
                            await asyncio.to_thread(self.retire, lambda: store, item["id"], present)
                        item.update(count=len(present)-restricted, last_sync=now(),
                                    state="Limit reached" if capped else f"{restricted} skipped" if restricted else "Synced")
                    except InterruptedError:
                        return False
                    except (OSError, ValueError):
                        item["state"] = "Unavailable"
                await asyncio.to_thread(self.save, items)
                await asyncio.to_thread(store.backup)
                return True
            finally:
                if imported:
                    # Count only. Keep individual rule exceptions and explicit imports auditable.
                    await asyncio.to_thread(self.registry.rules.audit, "import_knowledge", {},
                                            None, "success", summary=f"watch sync: {imported} imported")

    async def run(self):
        loop = asyncio.get_running_loop()
        next_sync = next_discovery = 0
        while True:
            interval = max(1, settings.WATCH_SYNC_SECONDS)
            if loop.time() >= next_sync:
                try:
                    finished = await self.sync()
                except Exception:
                    logger.warning("Watched folder sync unavailable")
                    finished = True
                next_sync = loop.time() + (interval if finished else 15)
            if loop.time() >= next_discovery:
                try:
                    async with self.lock:
                        complete = await asyncio.to_thread(self.discover)
                except Exception:
                    logger.warning("Proactive discovery unavailable")
                    complete = True
                next_discovery = loop.time() + (interval if complete else 60)
            try:
                await asyncio.wait_for(self.wake.wait(), max(1, min(next_sync,next_discovery)-loop.time()))
                self.wake.clear()
                next_sync = next_discovery = 0
            except asyncio.TimeoutError:
                pass
