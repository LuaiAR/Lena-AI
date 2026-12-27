import asyncio
import json
import sqlite3
from contextlib import closing

from core.projects_db import ProjectsDB
from mobile.gateway import ALLOWED
from mobile.library import snapshot
from mobile.routes import Routes


def test_library(tmp_path):
    assert "sync" in ALLOWED
    ProjectsDB(tmp_path).upsert("Example", objective="Build")
    with closing(sqlite3.connect(tmp_path / "turns.sqlite")) as db:
        db.execute("create table turns(id integer primary key,user,assistant,trace)")
        db.executemany("insert into turns values(null,?,?,?)", [
            (str(i), "answer", "internal") for i in range(24)
        ])
        db.commit()
    folder = tmp_path / "memory"
    folder.mkdir()
    (folder / "long_term.json").write_text(json.dumps([
        {"content": "safe"},
        {"content": "password: example"},
        *[{"content": flag, "metadata": {flag: True}}
          for flag in ("archived", "private", "needs_review")],
    ]), encoding="utf-8")
    data = snapshot(tmp_path)
    assert data["Memory"] == ["safe"]
    assert len(data["Recent"]) == 20
    assert data["Recent"][0] == "23\n\nanswer"
    assert data["Projects"][0].startswith("Example\nBuild")


def test_updates_are_separate(tmp_path):
    routes = Routes(tmp_path, tmp_path, "")
    replies = []

    async def send(data):
        replies.append(data)

    asyncio.run(routes("test", "tasks", {"updates": True}, [], send))
    assert replies == [{"updates": []}]
    asyncio.run(routes("test", "sync", {}, [], send))
    assert replies[-1] == {"library": {"Recent": [], "Memory": [], "Projects": []}}


def test_library_import_during_parent_watch(tmp_path):
    """Loading native modules must not wait for the supervisor to exit."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    script = """
import threading
from mobile.desktop import wait_parent
watcher = threading.Thread(target=wait_parent)
watcher.start()
from mobile.library import snapshot
from core.config import settings
assert watcher.is_alive()
assert not snapshot(settings.DATA_DIR)["Recent"]
print("ready", flush=True)
watcher.join(5)
assert not watcher.is_alive()
"""
    import queue
    import threading

    with subprocess.Popen(
        [sys.executable, "-B", "-c", script],
        cwd=Path(__file__).resolve().parents[1],
        env=dict(os.environ, LENA_DATA_DIR=str(tmp_path)),
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    ) as child:
        result = queue.Queue()
        threading.Thread(target=lambda: result.put(child.stdout.readline()), daemon=True).start()
        try:
            assert result.get(timeout=15).strip() == "ready"
            child.stdin.close()
            assert child.wait(timeout=8) == 0
        finally:
            if child.poll() is None:
                child.kill()
