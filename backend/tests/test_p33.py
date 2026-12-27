"""P33: tool calls cut by the output token limit are recoverable, not fatal."""
import json
from unittest.mock import AsyncMock, patch

import pytest
from agent import orchestrator
from agent.llm import Done, ToolCallsReady
from skills.base import SkillResult
from skills.base import SkillResultStatus as Status

TOOL = [{"type": "function", "function": {
    "name": "read_file",
    "description": "Read a text file",
    "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                   "required": ["path"]}}}]


def truncated_call():
    args = json.dumps({"path": "missing.txt"})[:14]  # '{"path": "missi'
    return {
        "tool_calls": [{"id": "c1", "type": "function",
                        "function": {"name": "read_file", "arguments": args}}],
        "finish": "length",
    }


@pytest.mark.asyncio
async def test_llm_flags_truncation_instead_of_raising(brain, fake_llama):
    fake_llama.script.append(truncated_call())
    events = [e async for e in brain.client.stream_chat(
        [{"role": "user", "content": "Read missing.txt"}], TOOL, "tools")]
    ready = [e for e in events if isinstance(e, ToolCallsReady)]
    assert ready and ready[0].truncated
    assert isinstance(events[-1], Done) and events[-1].finish_reason == "length"


@pytest.mark.asyncio
async def test_truncated_call_is_reasked_not_repaired(brain, fake_llama):
    fake_llama.script.extend([truncated_call(), {
        "tool_calls": [{"id": "c2", "type": "function",
                        "function": {"name": "read_file",
                                     "arguments": json.dumps({"path": "missing.txt"})}}],
    }, "Finished."])

    async def execute(*args):
        return SkillResult(status=Status.SUCCESS, message="done")

    with patch.object(orchestrator.skill_registry, "execute_tool",
                      new_callable=AsyncMock, side_effect=execute) as dispatch:
        answer = await brain.process("Read missing.txt")
    assert answer == "Finished."
    assert [c.args[0] for c in dispatch.await_args_list] == ["read_file"]
    bodies = fake_llama.requests
    # Re-ask goes straight back to tools mode with a hint, no repair detour.
    # A third request then produces the final answer after the tool result.
    assert len(bodies) == 3
    assert "You repair tool-call arguments" not in bodies[1]["messages"][0]["content"]
    assert "truncated by the output token limit" in str(bodies[1]["messages"])
    from core.config import settings
    assert bodies[1]["max_tokens"] == settings.LLM_TOOL_MAX_TOKENS


@pytest.mark.asyncio
async def test_persistent_truncation_stops_after_bounded_retries(brain, fake_llama):
    fake_llama.script.extend([truncated_call() for _ in range(3)])

    async def execute(*args):
        raise AssertionError("no tool should dispatch")

    with patch.object(orchestrator.skill_registry, "execute_tool",
                      new_callable=AsyncMock, side_effect=execute):
        answer = await brain.process("Read missing.txt")
    assert "token limit" in answer
    assert len(fake_llama.requests) == 3
