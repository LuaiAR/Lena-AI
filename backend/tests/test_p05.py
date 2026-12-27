import asyncio
import json
import os
from unittest.mock import patch

import pytest
from agent import local_brain, orchestrator
from agent.turn_context import CLOCK, TurnContext
from core import tokens
from core.config import settings
from core.write_behind import WriteBehind
from rules.store import Store
from skills import engine


@pytest.mark.asyncio
async def test_prefix_stability(brain, fake_llama):
    fake_llama.script.extend(
        [
            "Blue.",
            {
                "tool_calls": [
                    {
                        "id": "a",
                        "type": "function",
                        "function": {"name": "list_tasks", "arguments": "{}"},
                    }
                ]
            },
            "All done.",
        ]
    )
    with patch.object(brain, "_choose_tools", side_effect=AssertionError):
        await brain.process("Reply with just the word blue.")
        await brain.process("List tasks due tomorrow")
    first, second, followup = fake_llama.requests
    for row in (first, second, followup):
        assert row["messages"][0] == {
            "role": "system",
            "content": brain.stable_system_prompt,
        }
        assert json.dumps(row["tools"]) == json.dumps(first["tools"])
    assert (
        second["messages"][:-1] == followup["messages"][: len(second["messages"]) - 1]
    )
    assert "Local clock" not in first["messages"][-1]["content"]
    assert "Local clock" not in second["messages"][-1]["content"]
    assert second["messages"][1]["content"] == "Reply with just the word blue."
    assert followup["messages"][-1]["role"] == "tool"


def test_context_order():
    turn = TurnContext()
    turn.add("summary", "last")
    turn.add("desktop", "first")
    assert (
        turn.render() == "[context]\nfirst\nlast\n[/context]\nCurrent user request:\n"
    )
    assert all(CLOCK.search(s) for s in ("3 p.m.", "Next WEEK", "o'clock", "7a.m."))
    assert not CLOCK.search("update my timeline")


@pytest.mark.asyncio
async def test_catalog_and_budget(brain, fake_llama):
    reg = orchestrator.skill_registry
    tools = reg.get_all_tools()
    names = [t["function"]["name"] for t in tools]
    assert tokens.count(tokens.schema_json(tools)) <= settings.TOOL_SCHEMA_BUDGET_TOKENS
    assert not {"run_command", "get_current_directory"} & set(names)
    hidden = reg.get_all_tools(include_hidden=True)
    assert not any("x-hidden" in t for t in hidden)
    assert "run_command" in {t["function"]["name"] for t in hidden}
    assert (
        await reg.execute_tool("get_current_directory", {})
    ).status.value == "success"
    for tool in hidden:
        fn = tool["function"]
        assert len(fn.get("description", "")) <= 140
        for prop in fn.get("parameters", {}).get("properties", {}).values():
            assert "default" not in prop and len(prop.get("description", "")) <= 60
    answer = local_brain.inventory_answer("List your skills", reg)
    assert "read_file" in answer
    assert await brain.process("What tools do you have?") == answer
    assert await brain.process("What can you do?") == answer
    assert not fake_llama.requests


@pytest.mark.asyncio
async def test_budget_switch(fake_llama, monkeypatch):
    from skills.registry import SkillRegistry

    monkeypatch.setattr(orchestrator, "skill_registry", SkillRegistry())
    monkeypatch.setattr(settings, "TOOL_SCHEMA_BUDGET_TOKENS", 1)
    bot = await asyncio.to_thread(orchestrator.Orchestrator)
    try:
        assert bot.tool_selection == "keyword" and settings.TOOL_SELECTION == "all"
        await bot.process("Read file sample.txt")
        names = {t["function"]["name"] for t in fake_llama.requests[0]["tools"]}
        assert {
            "read_file",
            "list_directory",
            "recall",
            "run_shell",
            "search_web",
            "write_file",
        } <= names
        await bot.process("List my tasks")
        first, second = fake_llama.requests
        assert second["tools"][: len(first["tools"])] == first["tools"]
        assert "list_tasks" in {t["function"]["name"] for t in second["tools"]}
        assert len(second["tools"]) <= 25
    finally:
        await bot.client.close()


def test_write_behind(tmp_path, monkeypatch):
    writer = WriteBehind(interval=60)
    monkeypatch.setattr("core.write_behind.writes", writer)
    store = Store(tmp_path, "demo")
    writer.start()
    try:
        for _ in range(3):
            engine.track(tmp_path, "demo", True)
            engine.track(tmp_path, sequence=["first", "second"])
            store.audit("example", {"value": "private"}, None, "success")
        assert not (store.root / "audit.jsonl").exists()
    finally:
        writer.close()
    logs = (store.root / "audit.jsonl").read_text(encoding="utf-8")
    assert "private" not in logs and len(logs.splitlines()) == 3
    assert (
        json.loads((tmp_path / "skills/outcomes.json").read_bytes())["demo"]["success"]
        == 3
    )
    assert len((tmp_path / "skills/usage.jsonl").read_bytes().splitlines()) == 3
    assert len(list((tmp_path / "skills/proposals").glob("*.json"))) == 1


@pytest.mark.llama
@pytest.mark.asyncio
@pytest.mark.skipif(
    os.getenv("LENA_TEST_LLAMA") != "1", reason="opt in with LENA_TEST_LLAMA=1"
)
async def test_real_cache(monkeypatch):
    from skills.registry import SkillRegistry

    monkeypatch.setattr(orchestrator, "skill_registry", SkillRegistry())
    bot = await asyncio.to_thread(orchestrator.Orchestrator)
    try:
        with patch.object(
            orchestrator.skill_registry, "execute_tool", side_effect=AssertionError
        ):
            await bot.process("Reply with just the word blue.")
            await bot.process("Reply with just the word green.")
        counters = bot.get_recent_traces()[-1]["counters"]
        cached, new = counters["cached_tokens"], counters["prompt_tokens"]
        print("cache_n", cached, "prompt_n", new)
        assert new > 0 and cached / new > 0.8
        assert cached / (new + cached) > 0.8
    finally:
        await bot.client.close()


def test_marker_transitions(monkeypatch):
    from resources.monitor import Monitor

    m = Monitor()
    m.publisher = object()
    monkeypatch.setattr(m, "_busy", lambda: any(m.counts.values()))
    with m.activity("turn"), m.activity("vision"):
        m.changed()
    assert m.transitions.get_nowait() is True
    assert m.transitions.get_nowait() is False
    assert m.transitions.empty()


def test_periodic_flush():
    import threading

    writer = WriteBehind(interval=0.03)
    event = threading.Event()
    writer.start()
    try:
        writer.submit(lambda root, items: event.set(), None, "tick")
        assert event.wait(timeout=2)
    finally:
        writer.close()
