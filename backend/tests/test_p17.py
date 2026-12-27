import json
from unittest.mock import AsyncMock, Mock, patch

import pytest

from bridge.graph import build, uid
from bridge.memories import change, library
from bridge.snapshots import Snapshots
from core import turns_db
from core.config import settings
from experience.capture import Recoveries
from memory.long_term import LongTermMemory


@pytest.fixture
def notes(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "MEMORY_DIR", tmp_path)
    return LongTermMemory(offline=True)


def test_legacy_and_flags(notes):
    old = [{"content": "Project Atlas", "category": "project", "created_at": "2020-01-01"},
           {"content": "project atlas", "category": "fact"}]
    original = json.dumps(old)
    notes.memory_file.write_text(original, encoding="utf-8")
    rows = library(notes)["rows"]
    assert "Check age" in rows[0]["flags"]
    assert all("Duplicate" in r["flags"] for r in rows)
    assert notes.memory_file.read_text(encoding="utf-8") == original
    change(notes, dict(action="archive", version=rows[0]["version"]))
    assert len(notes.available()) == 1
    assert notes.get_all()[1] == old[1]


def test_conflicts_and_review(notes):
    notes.add("My editor is Code", "preference")
    notes.add("My editor is Vim", "preference")
    assert all("Possible conflict" in r["flags"] for r in library(notes)["rows"])
    assert not notes.search("editor")
    notes.change(library(notes)["rows"][0]["version"], "archive")
    current, = notes.search("editor")
    notes.mark_for_review(current["id"])
    assert not notes.search("editor") and not notes.available()
    row = next(r for r in library(notes)["rows"] if "Needs review" in r["flags"])
    notes.change(row["version"], "verify")
    assert notes.search("editor")


@pytest.mark.asyncio
async def test_edit_refresh_and_stale_write(notes, tmp_path):
    snapshots = Snapshots(Mock(long_memory=notes), Mock(), tmp_path)
    send = AsyncMock()
    async def command(**kwargs):
        await snapshots.handle(dict(type="memory_change", **kwargs), send)
        return send.await_args.args[0]["payload"]
    first = await command(action="add", content="Red studio")
    row, = first["rows"]
    assert row["source"] == "Neural Core" and notes.search("red")
    changed = await command(action="edit", version=row["version"], content="Blue studio", category="project")
    assert not notes.search("red") and notes.search("blue")
    assert changed["rows"][0]["id"] == row["id"]
    assert "error" in await command(action="archive", version=row["version"])
    archived = await command(action="archive", version=changed["rows"][0]["version"])
    assert not notes.search("blue")
    await command(action="restore", version=archived["rows"][0]["version"])
    assert LongTermMemory(offline=True).search("blue")


def test_privacy_and_full_library(notes):
    notes.add("password: example", metadata={"extra": "do not send"})
    assert not notes.search("example") and not notes.available()
    for n in range(51):
        notes.add(f"Row {n}")
    rows = library(notes)["rows"]
    assert len(rows) == 52 and "example" not in str(rows) and "do not send" not in str(rows)
    with pytest.raises(ValueError):
        change(notes, dict(action="add", content="password: example"))


@pytest.mark.asyncio
async def test_style_and_history_references(brain, notes, fake_llama, monkeypatch):
    brain.long_memory = notes
    monkeypatch.setattr(settings, "ENABLE_LONG_TERM_MEMORY", True)
    change(notes, dict(action="add", content="Use short sentences.", category="reply_style"))
    assert notes.context_notes("weather", 1)[0]["_reason"] == "Reply style"
    fake_llama.script.append("Blue.")
    with patch.object(turns_db, "add_turn") as save:
        await brain.process("Reply with just the word blue.")
    payload = save.call_args.args[-1]
    ref, = payload["memories"]
    assert ref == dict(version=library(notes)["rows"][0]["version"], reason="Reply style")
    assert "short sentences" not in str(payload)
    notes.change(ref["version"], "archive")
    assert not notes.context_notes("weather", 1)


def test_graph_links_and_exclusions(notes, tmp_path):
    notes.add("Gallery lights", "project", metadata={"experience": "lesson1"})
    notes.add("Gallery lights password: example")
    bot = Mock(long_memory=notes, tasks=None, experiences=None)
    registry = Mock()
    registry.list_skills.return_value = []
    snapshots = Snapshots(bot, registry, tmp_path)
    snapshots.lessons = lambda: [dict(id="lesson1", approval="approved", scope="workflow",
        improvement="Use softer lights", flags=[], source="tool_recovery", created_at="")]
    visible, = [r for r in library(notes)["rows"] if r["editable"]]
    graph = build(snapshots.records())
    assert len(graph["nodes"]) == 2
    assert dict(source=visible["id"], target=uid("lesson", "lesson1"),
                type="same source") in graph["edges"]
    notes.change(visible["version"], "archive")
    assert not snapshots.records()["note"]


def test_learn_without_saving_arguments():
    recovery = Recoveries()
    recovery.observe("edit_file", {}, False, "Missing required argument: old_text.", None)
    recovery.observe("edit_file", {"old_text": "confidential text"}, True, "", None)
    assert recovery.candidate["error"] == "invalid old_text"
    assert "confidential" not in str(recovery.candidate)
