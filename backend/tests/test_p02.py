import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from core import tokens
from core.config import build_system_prefix, settings
from core.llm_options import llm_options
from core.server import read_props, vision_enabled
from core.text import coerce_arguments, fallback_function, strip_think
from memory.short_term import ShortTermMemory
from skills.base import SkillResult, SkillResultStatus
from voice.pipeline import VoicePipeline


@pytest.mark.parametrize(
    "kind,value,expected",
    [
        ("integer", "42", 42),
        ("boolean", "False", False),
        ("boolean", "true", True),
        ("number", "1.75", 1.75),
        ("array", '["a"]', ["a"]),
        ("object", '{"id":1}', {"id": 1}),
        ("integer", "2.1", "2.1"),
        ("boolean", "maybe", "maybe"),
        ("number", "nan", "nan"),
        ("string", "001", "001"),
        ("array", "{}", "{}"),
    ],
)
def test_coercion(kind, value, expected):
    schema = {"properties": {"key": {"type": kind}}}
    result = coerce_arguments(schema, {"key": value})["key"]
    assert type(result) is type(expected) and result == expected


@pytest.mark.parametrize(
    "text",
    [
        "<think>secret</think>Answer",
        "Answer<THINK>secret",
        "secret</think>Answer",
        "<think>secret<think>nested</think>hidden</think>Answer",
    ],
)
def test_hidden(text):
    assert strip_think(text) == VoicePipeline._clean_for_speech(text) == "Answer"
    memory = ShortTermMemory()
    memory.add("assistant", text)
    assert memory.get_messages()[0]["content"] == "Answer"


@pytest.mark.asyncio
async def test_display_and_options(brain, fake_llama):
    prefix = build_system_prefix("lena-brain", brain.llama_url)
    assert settings.LLM_DISPLAY_NAME in prefix and "lena-brain" not in prefix
    assert settings.LLM_DISPLAY_NAME in brain.stable_system_prompt
    assert llm_options("tools")["temperature"] < llm_options("chat")["temperature"]
    for mode in ("chat", "tools", "thinking"):
        fake_llama.script.append(
            {"content": "<think>hidden</think>OK", "reasoning_content": "private"}
        )
        result = await brain._chat_call(
            [{"role": "user", "content": "Hi"}],
            [{"type": "function", "function": {"name": "demo"}}]
            if mode == "tools"
            else [],
            thinking=mode == "thinking",
        )
        assert result["message"] == {"role": "assistant", "content": "OK", "tool_calls": []}
        request = fake_llama.requests[-1]
        assert request["model"] == "lena-brain"
        assert request["chat_template_kwargs"]["enable_thinking"] == (
            mode == "thinking"
        )
        assert request["max_tokens"] == llm_options(mode)["max_tokens"]
        assert "min_p" in request and "top_k" in request


@pytest.mark.asyncio
@pytest.mark.parametrize("format_name", ["native", "json", "xml"])
async def test_tools(brain, fake_llama, format_name):
    from agent.orchestrator import skill_registry

    fn = {"name": "list_processes", "arguments": {"limit": "3"}}
    if format_name == "native":
        fn["arguments"] = json.dumps(fn["arguments"])
        reply = {
            "content": None,
            "tool_calls": [{"id": "id1", "type": "function", "function": fn}],
        }
    elif format_name == "json":
        reply = "<tool_call>" + json.dumps(fn) + "</tool_call>"
    else:
        reply = "<tool_call>\n<function=list_processes>\n<parameter=limit>\n3\n</parameter>\n</function>\n</tool_call>"
    fake_llama.script.extend([reply, "<think>secret</think>Done."])
    execute = AsyncMock(
        return_value=SkillResult(status=SkillResultStatus.SUCCESS, message="Complete")
    )
    with patch.object(skill_registry, "execute_tool", execute):
        result = await brain.process("List running processes, limit 3")
    execute.assert_awaited_once_with("list_processes", {"limit": 3})
    assert "secret" not in result and "secret" not in str(
        brain.short_memory.get_messages()
    )
    assert fake_llama.requests[-1]["messages"][-1]["role"] == "tool"


@pytest.mark.asyncio
async def test_hidden_call(brain, fake_llama):
    from agent.orchestrator import skill_registry

    fake_llama.script.append(
        '<think><tool_call>{"name":"list_tasks"}</tool_call></think>Visible.'
    )
    with patch.object(
        skill_registry, "execute_tool", new_callable=AsyncMock
    ) as execute:
        assert await brain.process("Please greet me.") == "Visible."
        execute.assert_not_awaited()


def test_malformed():
    with pytest.raises(ValueError):
        fallback_function("<function=x><parameter=y>1</function>")


def test_vision(monkeypatch, fake_llama):
    monkeypatch.delenv("LENA_VISION")
    monkeypatch.setattr(settings, "LENA_MMPROJ", "")
    assert not vision_enabled({})
    assert vision_enabled(read_props(fake_llama.url))
    monkeypatch.setattr(settings, "LENA_MMPROJ", "paired.gguf")
    assert vision_enabled({}) and not vision_enabled({"modalities": {"vision": False}})
    monkeypatch.setenv("LENA_VISION", "0")
    assert not vision_enabled(fake_llama.props)
    monkeypatch.setenv("LENA_VISION", "1")
    assert vision_enabled({"modalities": {"vision": False}})


def test_vision_skill_fails_gracefully_without_vision(monkeypatch, fake_llama):
    from skills.vision import VisionSkill

    monkeypatch.delenv("LENA_VISION")
    monkeypatch.setattr(settings, "LENA_MMPROJ", "")
    fake_llama.props["modalities"]["vision"] = False
    result = VisionSkill()._execute("analyze_screen", {"question": "What is on screen?"})
    assert result.status == SkillResultStatus.ERROR
    assert "no vision model configured" in result.message.lower()


def test_startup(monkeypatch, fake_llama):
    fake_llama.props["default_generation_settings"]["n_ctx"] = 512
    with patch("core.server.logger.warning") as warning:
        read_props(fake_llama.url)
        warning.assert_called_once()
    monkeypatch.setattr(settings, "LLM_CALIBRATE_TOKENS", True)
    monkeypatch.setattr(tokens, "_calibrated", False)
    monkeypatch.setattr(tokens, "CHARS_PER_TOKEN", 3.2)
    tokens.calibrate(fake_llama.url, "abc def", [])
    assert tokens.CHARS_PER_TOKEN == 4.5
    tokens.calibrate(fake_llama.url, "different", [])
    assert tokens.CHARS_PER_TOKEN == 4.5


@pytest.mark.llama
@pytest.mark.skipif(
    os.getenv("LENA_TEST_LLAMA") != "1", reason="opt in with LENA_TEST_LLAMA=1"
)
@pytest.mark.timeout(180)
def test_real_server():
    script = Path(__file__).resolve().parents[2] / "scripts" / "check_llama.py"
    subprocess.run(
        [sys.executable, str(script)],
        check=True,
        timeout=165,
        encoding="utf-8",
        errors="replace",
    )


def test_catalog_alias(tmp_path):
    import struct

    from bridge import model_catalog

    for filename in [model_catalog.DEFAULT, "mmproj-" + model_catalog.DEFAULT]:
        (tmp_path / filename).write_bytes(
            struct.pack("<4sIQQ", b"GGUF", 3, 8, 200) + bytes(64)
        )
    (row,) = model_catalog.describe("lena-brain", 12288, tmp_path)
    assert row["active"] and row["vision"]


def test_compact_profile(brain):
    from agent.orchestrator import skill_registry

    profile = brain._capability_profile()
    assert settings.LLM_DISPLAY_NAME in profile
    for tool in skill_registry.capability_catalog():
        assert (
            tool["name"] + ("*" if tool["may_require_confirmation"] else "")
            in profile
        )
