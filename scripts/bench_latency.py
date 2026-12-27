"""Run from repository root. Measurements use disposable memory and no playback."""

import argparse
import asyncio
import glob
import os
import sys
import tempfile
from datetime import date
from pathlib import Path
from statistics import median, quantiles

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
TARGETS = {
    "endpoint_ms": 600,
    "stt_ms": 500,
    "ttft_ms": 1000,
    "time_to_first_audio_ms": 2000,
}


def report(rows, model, mode):
    lines = [
        f"# {mode} latency on {date.today()}",
        "",
        f"{model}, {len(rows)} turn(s), streaming. Temporary storage, RAG off, only list_tasks allowed.",
        "TTFT measures the first visible text or tool delta. WAV replay adds the detected hangover in sample time. First audio means PCM ready, excluding playback.",
        "Times in milliseconds. Missing measurements appear as dashes. P95 uses inclusive interpolation.",
        "",
        "|Stage|Samples|p50|p95|Target|p50 result|",
        "|---|---:|---:|---:|---:|---|",
    ]
    for key in dict.fromkeys(k for row in rows for k in row if k.endswith("_ms")):
        values = [r[key] for r in rows if r.get(key) is not None]
        target = 4000 if mode=="One tool" and key=="time_to_first_audio_ms" else TARGETS.get(key)
        mid = high = result = "-"
        if values:
            mid = round(median(values), 2)
            high = round(
                quantiles(values, n=100, method="inclusive")[94]
                if len(values) > 1
                else values[0],
                2,
            )
            if target:
                result = "pass" if mid <= target else "over"
        lines.append(f"|{key}|{len(values)}|{mid}|{high}|{target or '-'}|{result}|")
    lines.extend(
        [
            "",
            "## Per-turn server counters",
            "",
            "|Turn|Prompt|Cached|Generated|Decode tokens/s|Tools|",
            "|---|---:|---:|---:|---:|---:|",
        ]
    )
    for i, row in enumerate(rows, 1):
        c = row["counters"]
        lines.append(
            f"|{i}|{c['prompt_tokens']}|{c['cached_tokens']}|{c['completion_tokens']}|{round(c.get('decode_tps', 0), 2)}|{c['tool_calls']}|"
        )
    return "\n".join(lines) + "\n"


def endpoint(path):
    import numpy as np
    from core.config import settings
    from faster_whisper.audio import decode_audio
    from voice.vad import VAD

    samples = decode_audio(path, sampling_rate=16000)
    detector = VAD(hangover=settings.VAD_HANGOVER_MS)
    padded = np.pad(samples, (0, 16000 + detector.hangover * 512))
    for i in range(0, len(padded) - 511, 512):
        if detector.feed(padded[i:i+512]) == "end":
            return detector.quiet * .032, padded[:i+512]
    raise ValueError(f"No speech detected in {path}")


async def benchmark(args):
    from agent.orchestrator import Orchestrator, TurnIO, skill_registry
    from core import trace
    from loguru import logger
    from skills.base import SkillResult, SkillResultStatus

    logger.remove()
    brain = await asyncio.to_thread(Orchestrator)

    dispatch = skill_registry.execute_tool
    async def blocked(name, arguments):
        if args.wav and name == "list_tasks":
            return await dispatch(name, arguments)
        return SkillResult(
            status=SkillResultStatus.ERROR, message="Benchmark disables tool execution"
        )

    skill_registry.execute_tool = blocked
    inputs = [args.text]
    if args.wav:
        from voice.pipeline import VoicePipeline

        inputs = [p for pattern in args.wav for p in sorted(glob.glob(pattern))]
        if not inputs:
            raise SystemExit("No WAV files matched")
        voice = await asyncio.to_thread(VoicePipeline, brain)
        await voice.prepare_acknowledgements()
    rows = []
    for i in range(args.n):
        item = inputs[i % len(inputs)]
        if args.wav:
            brain.short_memory.clear()
        async with trace.turn(brain) as t:
            prompt = item
            if args.wav:
                delay, samples = await asyncio.to_thread(endpoint, item)
                t.mark("wav_start")
                t.marks["wav_start"] -= delay
                t.marks["speech_end"] = t.marks["wav_start"]
                t.mark("stt_start")
                prompt, _ = await asyncio.to_thread(voice.stt.transcribe, samples, 16000)
                t.mark("stt_end")
                async with voice.speech_stream(playback=False) as feed:
                    await brain.process_stream(prompt, TurnIO(spoken=True, on_text_delta=feed))
            else:
                await brain.process(prompt)
            if "first_token" not in t.marks:
                raise SystemExit(
                    "No completion received. Check the server and use a model-bound prompt."
                )
        rows.append(t.to_dict())
    await brain.client.close()
    if not args.wav:
        return report(rows, brain.model, "Text")
    groups = [("Plain",0),("One tool",1),("Multiple tools",2)]
    output = ["# Voice replay", "Bundled fixtures are synthetic Kokoro speech. One file per turn in sorted rotation. Independent short memory. Groups use observed call counts."]
    for label, count in groups:
        group = [r for r in rows if min(2,r["counters"]["tool_calls"]) == count]
        if group:
            output.append(report(group,brain.model,label))
    return "\n\n".join(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--text")
    mode.add_argument("--wav", nargs="+")
    parser.add_argument("--n", type=int, default=1)
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
    )
    args = parser.parse_args()
    if args.output is None:
        args.output = ROOT / "docs" / "codex" / ("bench-final.md" if args.wav else "bench-text.md")
    if args.n < 1:
        parser.error("--n must be positive")
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(LENA_DATA_DIR=tmp, ENABLE_RAG="false")
        from core import turns_db
        try:
            result = asyncio.run(benchmark(args))
        finally:
            turns_db.close()
    print(result)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(result, encoding="utf-8")
