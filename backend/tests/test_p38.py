"""p38: first-turn context recall - fresh sessions no longer forget everything.

Short-term memory is not persisted, so every new session starts with an empty
history. Previously the whole per-turn context block (long-term notes, tasks,
experience, commitments, projects) was gated on `history`, so the first message
after a restart reached the model with zero context - the "she forgot about me
again" moment. These tests pin the fix: the block runs on the first turn too,
and the assistant-tail guard is preserved.
"""
import json
import sys
from pathlib import Path

import pytest
import pytest_asyncio

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.config import settings


@pytest_asyncio.fixture
async def fresh_brain(fake_llama, monkeypatch, tmp_path):
    """Orchestrator isolated in tmp: own DATA_DIR/MEMORY_DIR, empty long-term memory."""
    from agent import orchestrator
    from skills.registry import SkillRegistry

    monkeypatch.setattr(orchestrator, "skill_registry", SkillRegistry())
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path)
    monkeypatch.setattr(settings, "MEMORY_DIR", tmp_path / "memory")
    (tmp_path / "memory").mkdir(parents=True, exist_ok=True)
    import asyncio
    instance = await asyncio.to_thread(orchestrator.Orchestrator)
    yield instance
    await instance.client.close()


def _seed(tmp_path, notes):
    (tmp_path / "memory" / "long_term.json").write_text(json.dumps(notes), encoding="utf-8")


@pytest.mark.asyncio
async def test_first_turn_recalls_saved_notes(fresh_brain, tmp_path):
    _seed(tmp_path, [{"content": "Alex prefers terse answers", "category": "user_fact"},
                     {"content": "the garage door sticks in winter", "category": "home"}])
    messages, used = await fresh_brain._build_messages("what answers do I prefer")
    assert used, "memory recall must run on the first turn of a fresh session"
    body = messages[-1]["content"]
    assert "Saved notes" in body and "terse answers" in body
    assert body.endswith("what answers do I prefer")  # context prepended, text intact
    assert messages[-1]["role"] == "user"


@pytest.mark.asyncio
async def test_first_turn_without_notes_stays_clean(fresh_brain):
    messages, used = await fresh_brain._build_messages("hello there")
    assert used == []
    assert "Saved notes" not in messages[-1]["content"]
    assert messages[-1]["content"].endswith("hello there")


@pytest.mark.asyncio
async def test_first_turn_carries_commitments_and_projects(fresh_brain, monkeypatch):
    fresh_brain._open_commitments = "[checkin] confirm the render farm quote"
    monkeypatch.setattr(fresh_brain, "_project_context", lambda: "PROJECT: Blender rig - IK done")
    messages, _ = await fresh_brain._build_messages("status please")
    body = messages[-1]["content"]
    assert "confirm the render farm quote" in body
    assert "Blender rig - IK done" in body


@pytest.mark.asyncio
async def test_assistant_tail_skips_the_block(fresh_brain, tmp_path):
    _seed(tmp_path, [{"content": "Alex prefers terse answers", "category": "user_fact"}])
    fresh_brain.short_memory.add("user", "what answers do I prefer")
    fresh_brain.short_memory.add("assistant", "Short ones.")
    messages, _ = await fresh_brain._build_messages("thanks")
    body = messages[-1]["content"]
    assert "Saved notes" not in body and body.endswith("thanks")


@pytest.mark.asyncio
async def test_second_turn_still_recalls(fresh_brain, tmp_path):
    """Regression: the normal (non-empty history) path is unchanged."""
    _seed(tmp_path, [{"content": "Alex prefers terse answers", "category": "user_fact"}])
    fresh_brain.short_memory.add("user", "what answers do I prefer")
    messages, used = await fresh_brain._build_messages("what answers do I prefer")
    assert used and "Saved notes" in messages[-1]["content"]
