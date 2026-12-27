import asyncio
import json
from unittest.mock import AsyncMock, patch

import pytest
from agent import orchestrator, planning
from core.config import settings
from skills.base import SkillResult
from skills.base import SkillResultStatus as Status


def call(name, **args):
    return {
        "tool_calls": [
            {
                "id": "example",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)},
            }
        ]
    }


def result(error=""):
    return SkillResult(
        status=Status.ERROR if error else Status.SUCCESS, message=error or "done"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scenario",
    [
        "read",
        "shell",
        "loop",
        "denied",
        "malformed",
        "unknown",
        "duplicate",
        "hidden",
        "clock",
        "plan",
        "dry",
        "thinking",
        "verify",
    ],
)
async def test_recovery(brain, fake_llama, monkeypatch, scenario):
    read = call("read_file", path="missing.txt")
    write = call("write_file", path="demo.txt", content="hello")
    query = "Read missing.txt"
    expected = ["read_file"]
    output = "Finished."
    responses = [result()]
    steps = [read]
    if scenario == "read":
        steps += [call("list_directory", path="."), call("read_file", path="right.txt")]
        responses = [result("File not found: missing.txt"), result(), result()]
        expected += ["list_directory", "read_file"]
    elif scenario == "shell":
        query = "Run the command"
        steps = [call("run_shell", command="bad"), call("run_shell", command="dir")]
        expected = ["run_shell"] * 2
        responses = [result("Unknown command"), result()]
    elif scenario == "loop":
        steps = [read] * 3
        responses = [result("missing")] * 3
        expected *= 3
        output = "three times"
    elif scenario == "denied":
        responses = [result("Local approval was not granted.")]
        output = "approval was not granted"
    elif scenario == "malformed":
        bad = call("read_file")
        bad["tool_calls"][0]["function"]["arguments"] = "{oops"
        steps.insert(0, bad)
    elif scenario == "unknown":
        steps.insert(0, call("imaginary"))
    elif scenario == "duplicate":
        query = "Save a note"
        steps = [write, write]
        expected = ["write_file"]
    elif scenario == "hidden":
        steps = [call("get_current_directory")]
        expected = ["get_current_directory"]
    elif scenario == "clock":
        monkeypatch.setattr(settings, "TURN_MAX_SECONDS", 0.4)
        output = "Time limit"
    elif scenario == "plan":
        query = "Design a plan"
    elif scenario == "dry":
        query = "Plan only, don't run anything"
        expected = []
        output = "No tool was run"
    elif scenario == "thinking":
        query = "Think carefully about this"
        steps = expected = []
    elif scenario == "verify":
        query = "Write a report then read it"
        steps = [call("complete_task", id="x", result="done"), write, call("read_file", path="demo.txt")]
        responses = [result(), result()]
        expected = ["write_file", "read_file"]
    fake_llama.script.extend([*steps, "Finished."])

    async def execute(*args):
        if scenario == "clock":
            await asyncio.sleep(0.45)
        return responses.pop(0)

    with patch.object(
        orchestrator.skill_registry,
        "execute_tool",
        new_callable=AsyncMock,
        side_effect=execute,
    ) as dispatch:
        answer = await brain.process(query)
    assert output in answer
    assert [c.args[0] for c in dispatch.await_args_list] == expected
    bodies = fake_llama.requests
    if scenario in ("read", "shell", "unknown"):
        assert not bodies[0]["chat_template_kwargs"]["enable_thinking"]
        assert bodies[1]["chat_template_kwargs"]["enable_thinking"]
        assert bodies[1]["max_tokens"] == settings.LLM_THINKING_MAX_TOKENS
        assert "error" in bodies[1]["messages"][-1]["content"]
    if scenario == "malformed":
        # A bounded repair attempt (internal, no tools) precedes the steering retry.
        assert "You repair tool-call arguments" in bodies[1]["messages"][0]["content"]
        assert bodies[2]["chat_template_kwargs"]["enable_thinking"]
        assert bodies[2]["max_tokens"] == settings.LLM_THINKING_MAX_TOKENS
        assert "error" in bodies[2]["messages"][-1]["content"]
        assert "Required fields" in bodies[2]["messages"][-1]["content"]
    if scenario == "duplicate":
        assert "nothing repeated" in bodies[-1]["messages"][-1]["content"]
    if scenario == "loop":
        assert "already tried" in str(bodies[2]["messages"])
    if scenario == "thinking":
        assert bodies[0]["chat_template_kwargs"]["enable_thinking"]
    if scenario == "verify":
        assert "Verify first" in str(bodies[1]["messages"])
    if scenario in ("clock", "denied"):
        assert len(bodies) == 1


def test_read_hints():
    for path in ("notes.txt", "./folder/test.txt", "C:/work/file.txt", "my notes.txt"):
        assert planning.explicit_read("read " + path) == ("read_file", path)
    assert not planning.plan_only("show me a schedule")
