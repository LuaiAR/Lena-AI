import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from agent.llm import Done, ReasoningDelta, TextDelta, ThinkFilter, ToolCallsReady
from agent.orchestrator import TurnIO
from core.trace import Trace
from main import hud_chat
from skills.base import SkillResult, SkillResultStatus
from voice.pipeline import VoicePipeline


def tool(index=0, name="", arguments="", ident=""):
    return {
        "tool_calls": [
            {
                "index": index,
                "id": ident,
                "type": "function",
                "function": {"name": name, "arguments": arguments},
            }
        ]
    }


def test_think_filter():
    f = ThinkFilter()
    source = "Hello <THINK>x<think>secret</think>y</THINK>1 < 2.<think>unfinished"
    assert "".join(f.feed(c) for c in source) + f.finish() == "Hello 1 < 2."


@pytest.mark.asyncio
async def test_tiny_deltas_and_tail(brain, fake_llama):
    fake_llama.script.append(
        {
            "deltas": [
                {"reasoning_content": "private"},
                *list("<think>hide</think>Hello! More."),
            ],
            "timings": {"prompt_n": 8, "predicted_n": 12},
        }
    )
    t = Trace()
    delivered = []

    async def receive(text):
        assert "turn_end" not in t.marks
        delivered.append(text)

    result = await brain.process_stream("Tell me a story.", TurnIO(receive, trace=t))
    assert "".join(delivered) == result == "Hello! More."
    assert len(delivered) == len(result)
    assert (
        t.marks["request_sent"]
        <= t.marks["first_token"]
        <= t.marks["first_sentence"]
        < t.marks["turn_end"]
    )
    assert t.counters["prompt_tokens"] == 8 and t.counters["completion_tokens"] == 12
    assert "private" not in json.dumps(t.to_dict())
    assert fake_llama.requests[0]["stream_options"] == {"include_usage": True}


@pytest.mark.asyncio
async def test_interleaved_calls_and_malformed_json(brain, fake_llama):
    fake_llama.script.append(
        {
            "deltas": [
                {"reasoning_content": "secret"},
                tool(1, "sec", "{", "b"),
                tool(0, "fir", '{"n":', "a"),
                tool(1, "ond", "broken"),
                tool(0, "st", "4}"),
            ],
            "finish": "tool_calls",
            "usage": {"completion_tokens": 4, "prompt_tokens": 5, "total_tokens": 9},
        }
    )
    events = [e async for e in brain.client.stream_chat([], [], "chat")]
    assert isinstance(events[0], ReasoningDelta)
    assert isinstance(events[1], ToolCallsReady)
    first, second = events[1].calls
    assert first["function"] == {"name": "first", "arguments": {"n": 4}}
    assert second["function"] == {"name": "second", "arguments": "{broken"}
    assert [first["id"], second["id"]] == ["a", "b"]
    assert isinstance(events[-1], Done) and events[-1].finish_reason == "tool_calls"
    assert events[-1].usage["total_tokens"] == 9


@pytest.mark.asyncio
async def test_preamble_and_dispatch(brain, fake_llama):
    from agent.orchestrator import skill_registry

    fake_llama.script.extend(
        [
            {
                "deltas": [
                    "Let me check.",
                    tool(0, "list_", "{", "abc"),
                    tool(0, "tasks", "}"),
                ],
                "finish": "tool_calls",
            },
            "No tasks.",
        ]
    )
    seen = []

    async def run(name, args):
        assert seen == ["Let me check."]
        assert name == "list_tasks" and args == {}
        return SkillResult(status=SkillResultStatus.SUCCESS, message="Empty")

    with patch.object(skill_registry, "execute_tool", side_effect=run) as execute:
        result = await brain.process_stream("List my tasks", TurnIO(seen.append))
        execute.assert_awaited_once()
    assert result == "No tasks."
    assert "".join(seen) == "Let me check. No tasks."
    assert fake_llama.requests[-1]["messages"][-1]["tool_call_id"] == "abc"


@pytest.mark.asyncio
async def test_cancel_and_reuse(brain, fake_llama):
    from agent.orchestrator import skill_registry

    fake_llama.script.extend(
        [
            {
                "deltas": [
                    "A",
                    "B",
                    tool(0, "list_tasks", "{}", "abc"),
                    "later",
                    "later",
                ],
                "interval": 0.08,
            },
            "Next.",
        ]
    )
    cancel = asyncio.Event()
    sent = []

    def collect(text):
        sent.append(text)
        if len(sent) == 2:
            cancel.set()

    with patch.object(
        skill_registry, "execute_tool", new_callable=AsyncMock
    ) as execute:
        result = await brain.process_stream("List my tasks", TurnIO(collect, cancel))
        execute.assert_not_awaited()
    assert sent == ["A", "B"] and result == "AB"
    assert brain.short_memory.get_messages()[-1]["content"] == "AB [interrupted]"
    assert not brain._turn_lock.locked()
    assert await asyncio.to_thread(fake_llama.disconnected.wait, 2)
    assert await brain.process("Go on.") == "Next."


@pytest.mark.asyncio
async def test_cancel_during_stalled_tool(brain, fake_llama):
    from agent.orchestrator import skill_registry

    fake_llama.script.append(
        {
            "deltas": [tool(0, "list_tasks", "{", "a"), tool(arguments="}")],
            "interval": 2,
        }
    )
    t = Trace()
    cancel = asyncio.Event()
    with patch.object(
        skill_registry, "execute_tool", new_callable=AsyncMock
    ) as execute:
        task = asyncio.create_task(
            brain.process_stream("List my tasks", TurnIO(cancel=cancel, trace=t))
        )
        async with asyncio.timeout(5):
            while "first_token" not in t.marks:
                await asyncio.sleep(0.01)
        cancel.set()
        assert await asyncio.wait_for(task, 1) == ""
        execute.assert_not_awaited()
        assert t.note == "interrupted"


@pytest.mark.asyncio
async def test_fallback(brain, fake_llama):
    fake_llama.reject_stream = True
    fake_llama.script.append("<think>private</think>OK")
    events = [
        e
        async for e in brain.client.stream_chat(
            [{"role": "user", "content": "hi"}], [], "chat"
        )
    ]
    assert events[0] == TextDelta("OK") and isinstance(events[1], Done)
    assert [r["stream"] for r in fake_llama.requests] == [True, False]


@pytest.mark.asyncio
async def test_speech_starts_before_last_token(brain, fake_llama):
    fake_llama.script.append(
        {"deltas": ["First.", " Second sentence."], "interval": 0.25}
    )
    pipe = VoicePipeline.__new__(VoicePipeline)
    pipe.orchestrator = brain
    pipe._speech_lock = asyncio.Lock()
    pipe._generation = 0
    pipe.gate = Mock()
    pipe.tts = Mock()
    pipe.tts.synthesize_motion.return_value = ([0], 24000, [])
    pipe._set_state = AsyncMock()
    bridge = SimpleNamespace(broadcast=AsyncMock(), set_state=AsyncMock())
    spoken = []

    async def play(*args, **kwargs):
        spoken.append(len(bridge.broadcast.await_args_list))

    with (
        patch("voice.speech_motion.play_synced", side_effect=play),
        patch("voice.pipeline.resolve_device", return_value=None),
    ):
        await hud_chat(brain, pipe, bridge, "Tell me a story.", True, asyncio.Event())
    messages = [call.args[0] for call in bridge.broadcast.await_args_list]
    assert spoken[0] == 1 and len(spoken) == 2
    assert [m["type"] for m in messages] == [
        "reply.delta",
        "reply.delta",
        "reply.done",
        "chat_reply",
    ]
    assert len({m["id"] for m in messages}) == 1
    assert messages[-1]["reply"] == messages[-2]["text"] == "First. Second sentence."


@pytest.mark.asyncio
async def test_invalid_arguments_recover_without_dispatch(brain, fake_llama):
    from agent.orchestrator import skill_registry

    fake_llama.script.extend(
        [
            {"deltas": [tool(0, "list_tasks", "{oops", "abc")], "finish": "tool_calls"},
            "Please try again.",
        ]
    )
    with patch.object(
        skill_registry, "execute_tool", new_callable=AsyncMock
    ) as execute:
        result = await brain.process("List my tasks")
        execute.assert_not_awaited()
    # bodies: [0] main call, [1] bounded repair attempt, [2] steering retry.
    assert fake_llama.requests[1]["messages"][0]["content"].startswith(
        "You repair tool-call arguments")
    assert "malformed" in fake_llama.requests[2]["messages"][-1]["content"]
    assert result == "Please try again."


@pytest.mark.asyncio
async def test_hud_receives_cancel_while_turn_running(brain, fake_llama):
    from main import voice_loop

    fake_llama.script.append({"deltas": ["One ", "Two.", " Later."], "interval": 1})
    messages = asyncio.Queue()
    bridge = SimpleNamespace(
        start=AsyncMock(), broadcast=messages.put, set_state=AsyncMock()
    )
    pipeline = Mock()
    pipeline.set_mic_enabled = AsyncMock()

    async def receive():
        await bridge.on_message({"type": "chat_message", "text": "Write a poem."})
        start = await asyncio.wait_for(messages.get(), 4)
        assert start["type"] == "turn.started" and not start["paused"]
        first = await asyncio.wait_for(messages.get(), 4)
        assert first["type"] == "reply.delta" and first["id"] == start["id"]
        await bridge.on_message({"type": "set_mic", "enabled": False})
        pipeline.set_mic_enabled.assert_awaited_once_with(False)
        await bridge.on_message({"type": "reply.cancel", "id": first["id"]})
        done = await asyncio.wait_for(messages.get(), 1)
        assert done == {"type": "reply.done", "text": "One ", "id": first["id"]}
        assert (await messages.get())["type"] == "chat_reply"

    pipeline.run_loop = receive
    with (
        patch("bridge.server.bridge", bridge),
        patch("voice.pipeline.VoicePipeline", return_value=pipeline),
        patch("bridge.snapshots.Snapshots") as snapshots,
    ):
        snapshots.return_value.watch.run = AsyncMock()
        await voice_loop(brain)
    assert not brain._turn_lock.locked()


@pytest.mark.asyncio
async def test_fallback_markup_is_never_read_aloud(brain, fake_llama):
    from agent.orchestrator import skill_registry

    raw = '<tool_call>{"name":"list_tasks","arguments":{}}</tool_call>'
    fake_llama.script.extend([{"deltas": list(raw)}, "All clear."])
    sent = []
    with patch.object(
        skill_registry,
        "execute_tool",
        return_value=SkillResult(status=SkillResultStatus.SUCCESS, message="Empty"),
    ) as execute:
        await brain.process_stream("List my tasks", TurnIO(sent.append))
        execute.assert_awaited_once()
    assert sent == ["All clear."]
