"""Constrained argument-repair: pure helpers plus the orchestrator hook."""
from unittest.mock import AsyncMock, patch

import pytest

from agent import orchestrator as orchestrator_module
from agent.tool_repair import build_repair_messages, extract_json_object, response_formats
from skills.base import SkillResult, SkillResultStatus as Status


SCHEMA = {"type": "object",
          "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
          "required": ["path"]}


class TestExtractJsonObject:
    def test_plain_object(self):
        assert extract_json_object('{"path": "a.txt"}') == {"path": "a.txt"}

    def test_fenced_json(self):
        assert extract_json_object('```json\n{"a": 1}\n```') == {"a": 1}

    def test_object_inside_prose(self):
        assert extract_json_object('Sure: {"x": 2} done') == {"x": 2}

    def test_braces_inside_strings(self):
        assert extract_json_object('{"t": "{ } }"}') == {"t": "{ } }"}

    def test_unrecoverable(self):
        assert extract_json_object("{broken") is None
        assert extract_json_object("no json here") is None
        assert extract_json_object("") is None
        assert extract_json_object("[1, 2]") is None


class TestBuildRepairMessages:
    def test_shape_and_content(self):
        msgs = build_repair_messages("read_file", SCHEMA, "{path:")
        assert [m["role"] for m in msgs] == ["system", "user"]
        assert "path" in msgs[0]["content"] and "read_file" in msgs[1]["content"]

    def test_truncates_long_raw(self):
        msgs = build_repair_messages("t", {}, "x" * 9000)
        assert len(msgs[1]["content"]) < 5000

    def test_tolerates_bad_schema(self):
        msgs = build_repair_messages("t", None, "{}")
        assert "none" in msgs[0]["content"]


class TestResponseFormats:
    def test_escalating_levels(self):
        fmts = response_formats(SCHEMA)
        assert fmts[0]["type"] == "json_schema"
        assert fmts[0]["json_schema"]["schema"] is SCHEMA
        assert fmts[1] == {"type": "json_object"}
        assert fmts[2] is None

    def test_empty_schema_skips_strict_level(self):
        assert len(response_formats({})) == 2


class TestRepairArguments:
    """Drive Orchestrator._repair_arguments with a stubbed _chat_call."""

    def make_orch(self, handler):
        from agent.orchestrator import Orchestrator
        orch = Orchestrator.__new__(Orchestrator)
        calls = []

        async def fake_chat_call(messages, tools, *, thinking=False, internal=False,
                                 response_format=None):
            calls.append((messages, tools, response_format))
            return handler(len(calls), response_format)

        orch._chat_call = fake_chat_call
        return orch, calls

    @pytest.mark.asyncio
    async def test_first_level_success(self):
        orch, calls = self.make_orch(
            lambda n, fmt: {"message": {"content": '{"path": "a.txt"}'}})
        out = await orch._repair_arguments("read_file", SCHEMA, "{path:")
        assert out == {"path": "a.txt"}
        assert len(calls) == 1
        assert calls[0][2]["type"] == "json_schema"
        assert calls[0][1] is None  # no tools offered on the repair call

    @pytest.mark.asyncio
    async def test_falls_back_when_level_rejected(self):
        def handler(n, fmt):
            if n == 1:
                raise RuntimeError("server rejected json_schema")
            return {"message": {"content": '{"path": "b.txt"}'}}
        orch, calls = self.make_orch(handler)
        out = await orch._repair_arguments("read_file", SCHEMA, "{path:")
        assert out == {"path": "b.txt"}
        assert calls[1][2] == {"type": "json_object"}

    @pytest.mark.asyncio
    async def test_unparseable_reply_is_none(self):
        orch, calls = self.make_orch(
            lambda n, fmt: {"message": {"content": "I cannot fix this"}})
        assert await orch._repair_arguments("read_file", SCHEMA, "{path:") is None
        # A reply we *got* but cannot parse ends the attempt: escalating formats
        # only makes sense for server-side rejections (see the test above).
        assert len(calls) == 1

    @pytest.mark.asyncio
    async def test_empty_raw_never_calls(self):
        orch, calls = self.make_orch(lambda n, fmt: {"message": {"content": "{}"}})
        assert await orch._repair_arguments("read_file", SCHEMA, "") is None
        assert calls == []

# --- end-to-end: malformed arguments are repaired and the tool still runs ---


@pytest.mark.asyncio
async def test_orchestrator_repairs_malformed_arguments(brain, fake_llama):
    bad = {"tool_calls": [{"id": "x", "type": "function",
                           "function": {"name": "read_file", "arguments": '{"path": "demo.txt"'}}]}
    fake_llama.script.extend([bad, "Finished."])
    # The repair lane answers with the corrected JSON object.
    fake_llama.repairs.append({"content": '{"path": "demo.txt"}'})

    async def execute(name, *args, **kwargs):
        return SkillResult(status=Status.SUCCESS, message="done")

    with patch.object(orchestrator_module.skill_registry, "execute_tool",
                      new_callable=AsyncMock, side_effect=execute) as dispatch:
        answer = await brain.process("Read demo.txt")

    assert "Finished." in answer
    assert dispatch.await_count == 1
    assert dispatch.await_args_list[0].args[0] == "read_file"
    assert dispatch.await_args_list[0].args[1].get("path") == "demo.txt"
    # The repair request itself went through the dedicated lane, not the main script.
    repair_reqs = [r for r in fake_llama.requests
                   if (r.get("messages") or [{}])[0].get("content", "").startswith(
                       "You repair tool-call arguments")]
    assert len(repair_reqs) == 1


@pytest.mark.asyncio
async def test_failed_repair_falls_back_to_steering(brain, fake_llama):
    bad = {"tool_calls": [{"id": "x", "type": "function",
                           "function": {"name": "read_file", "arguments": "{oops"}}]}
    fake_llama.script.extend([bad, "Finished."])
    # Repair lane stays empty: fake replies "No repair available." -> steering path.

    async def execute(name, *args, **kwargs):
        return SkillResult(status=Status.SUCCESS, message="done")

    with patch.object(orchestrator_module.skill_registry, "execute_tool",
                      new_callable=AsyncMock, side_effect=execute) as dispatch:
        answer = await brain.process("Read demo.txt")

    # The agent must still terminate gracefully without hanging or crashing.
    assert dispatch.await_count == 0
    assert isinstance(answer, str)
    # ...and it tried the repair lane exactly once before steering.
    repair_reqs = [r for r in fake_llama.requests
                   if (r.get("messages") or [{}])[0].get("content", "").startswith(
                       "You repair tool-call arguments")]
    assert len(repair_reqs) == 1
