import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from core import trace


def test_trace():
    trace.mark("ignored")
    with trace.span("ignored"):
        assert trace.current_trace.get() is None
    t = trace.Trace()
    t.mark("x")
    t.marks["x"] = -1
    t.mark("x")
    assert t.marks["x"] == -1
    t.mark("x", overwrite=True)
    assert t.marks["x"] >= 0
    with t.span("work"):
        pass
    t.marks.update(
        speech_start=0,
        speech_end=3,
        stt_start=3.5,
        stt_end=4,
        turn_start=4,
        prompt_built=4.2,
        request_sent=4.3,
        first_token=4.6,
        first_sentence=4.7,
        tts_start=5,
        tts_end=5.1,
        first_audio=5.2,
        turn_end=6,
    )
    result = json.loads(json.dumps(t.to_dict()))
    assert result["work_ms"] >= 0
    assert result["endpoint_ms"] == result["stt_ms"] == 500
    assert result["prompt_build_ms"] == 200
    assert result["ttft_ms"] == 300
    assert result["first_sentence_ms"] == 400
    assert result["tts_first_chunk_ms"] == 100
    assert result["time_to_first_audio_ms"] == 2200
    assert result["total_ms"] == 3000
    del t.marks["speech_end"]
    assert t.to_dict()["time_to_first_audio_ms"] == 1200


@pytest.mark.asyncio
async def test_text_trace(brain, fake_llama):
    fake_llama.script.append(
        {
            "content": "Blue.",
            "timings": {
                "prompt_n": 5,
                "cache_n": 2,
                "predicted_n": 1,
                "predicted_per_second": 22,
            },
        }
    )
    with patch("bridge.server.bridge.broadcast", new_callable=AsyncMock) as send:
        await brain.process("Reply with just the word blue.")
    (row,) = brain.get_recent_traces()
    assert {"turn_start", "request_sent", "first_token", "turn_end"} <= row[
        "marks"
    ].keys()
    assert row["counters"]["decode_tps"] == 22
    assert row["counters"]["prompt_tokens"] == 5
    send.assert_any_await({"type": "trace", "payload": row})
    assert trace.current_trace.get() is None


def test_benchmark(fake_llama, tmp_path):
    fake_llama.script.append('{"kind":"question"}')
    output = tmp_path / "summary.md"
    script = Path(__file__).resolve().parents[2] / "scripts" / "bench_latency.py"
    import os

    subprocess.run(
        [
            sys.executable,
            str(script),
            "--text",
            "Reply with just the word blue.",
            "--output",
            str(output),
        ],
        env=dict(os.environ, LLAMA_BASE_URL=fake_llama.url + "/v1"),
        check=True,
        timeout=35,
        encoding="utf-8",
        errors="replace",
    )
    assert fake_llama.requests
    assert "|ttft_ms|1|" in output.read_text("utf-8")


@pytest.mark.asyncio
async def test_outer_turn_includes_tools_and_audio(brain):
    from types import SimpleNamespace

    from skills.approval import approve

    registry = AsyncMock()
    registry.execute_tool.return_value = SimpleNamespace(status="success")
    with patch("bridge.server.bridge.broadcast", side_effect=RuntimeError):
        async with trace.turn(brain) as t:
            t.mark("wav_start")
            await brain.process("Reply with just the word blue.")
            with patch("skills.approval._ask", return_value=True):
                assert await approve(registry, "example", {})
            await trace.execute(registry, "example", {})
            t.mark("first_audio")
            assert not brain.get_recent_traces()
    (row,) = brain.get_recent_traces()
    assert row["tools"][0]["status"] == "success"
    assert row["counters"]["tool_calls"] == 1
    assert row["approval_wait_ms"] > 0
    assert row["agent_ms"] < row["total_ms"]
    assert row["time_to_first_audio_ms"] == round(
        (t.marks["first_audio"] - t.marks["wav_start"]) * 1000, 3
    )


def test_cli_temp_path_with_braces(tmp_path):
    import os

    root = Path(__file__).resolve().parents[2]
    data = tmp_path / "{isolated}"
    subprocess.run(
        [sys.executable, str(root / "backend" / "main.py"), "--mode", "text"],
        input="/exit\n",
        env=dict(os.environ, LENA_DATA_DIR=str(data)),
        check=True,
        timeout=35,
        encoding="utf-8",
        errors="replace",
    )
    assert (data / "logs" / "lena.log").is_file()
