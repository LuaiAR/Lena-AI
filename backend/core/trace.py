"""Per-turn monotonic timing. Marks are seconds, output durations are milliseconds."""

import json
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

from loguru import logger


@dataclass
class Trace:
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    started: float = field(default_factory=lambda: time.perf_counter())
    marks: dict[str, float] = field(default_factory=dict)
    counters: dict = field(
        default_factory=lambda: {
            "tool_calls": 0,
            "prompt_tokens": 0,
            "cached_tokens": 0,
            "completion_tokens": 0,
        }
    )
    memories: list = field(default_factory=list)
    tools: list = field(default_factory=list)
    history: tuple | None = field(default=None, repr=False)
    note: str = ""
    durations: dict = field(default_factory=dict)

    def mark(self, name, overwrite=False):
        if overwrite or name not in self.marks:
            self.marks[name] = time.perf_counter() - self.started

    @contextmanager
    def span(self, name):
        start = time.perf_counter()
        try:
            yield
        finally:
            key = name + "_ms"
            self.durations[key] = (
                self.durations.get(key, 0) + (time.perf_counter() - start) * 1000
            )

    def to_dict(self):
        m = self.marks

        def delta(a, b):
            if a in m and b in m:
                return round((m[b] - m[a]) * 1000, 3)

        origin = "speech_end" if "speech_end" in m else "turn_start"
        if "wav_start" in m:
            origin = "wav_start"
        total = delta(origin, "turn_end")
        wait = self.durations.get("approval_wait_ms", 0)
        return dict(
            id=self.id,
            started=self.started,
            marks=m.copy(),
            counters=self.counters.copy(),
            tools=list(self.tools),
            memories=list(self.memories),
            note=self.note,
            **self.durations,
            endpoint_ms=delta("speech_end", "stt_start"),
            stt_ms=delta("stt_start", "stt_end"),
            prompt_build_ms=delta("turn_start", "prompt_built"),
            ttft_ms=delta("request_sent", "first_token"),
            first_sentence_ms=delta("request_sent", "first_sentence"),
            tts_first_chunk_ms=delta("tts_start", "tts_end"),
            time_to_first_audio_ms=delta(origin, "first_audio"),
            total_ms=total,
            agent_ms=None if total is None else round(total - wait, 3),
        )


current_trace: ContextVar[Trace | None] = ContextVar("current_trace", default=None)


def mark(name, overwrite=False):
    if t := current_trace.get():
        t.mark(name, overwrite)


@contextmanager
def span(name):
    if t := current_trace.get():
        with t.span(name):
            yield
    else:
        yield


def timings(values):
    t = current_trace.get()
    if not t or not isinstance(values, dict):
        return
    for key, counter in (
        ("prompt_n", "prompt_tokens"),
        ("cache_n", "cached_tokens"),
        ("predicted_n", "completion_tokens"),
    ):
        if isinstance(values.get(key), int):
            t.counters[counter] += values[key]
    if isinstance(values.get("predicted_per_second"), (float, int)):
        t.counters["decode_tps"] = values["predicted_per_second"]


async def execute(registry, name, arguments):
    t = current_trace.get()
    if not t:
        return await registry.execute_tool(name, arguments)
    t.mark("tool_start")
    start = time.perf_counter()
    status = "error"
    t.counters["tool_calls"] += 1
    try:
        result = await registry.execute_tool(name, arguments)
        status = getattr(result.status, "value", str(result.status))
        return result
    finally:
        t.mark("tool_end", overwrite=True)
        t.tools.append(
            {
                "name": name,
                "ms": round((time.perf_counter() - start) * 1000, 3),
                "status": status,
            }
        )


@asynccontextmanager
async def turn(owner, supplied=None):
    """Voice and HUD may own an outer turn that includes playback."""
    if current_trace.get() and (supplied is None or supplied is current_trace.get()):
        yield current_trace.get()
        return
    t = supplied or Trace()
    token = current_trace.set(t)
    try:
        yield t
    except Exception as exc:
        t.note = type(exc).__name__
        raise
    finally:
        current_trace.reset(token)
        if "turn_start" in t.marks:
            t.mark("turn_end")
            payload = t.to_dict()
            if t.history is not None:
                from core import turns_db
                try:
                    turns_db.add_turn(*t.history, payload)
                except Exception:
                    logger.exception("Could not enqueue turn history")
                t.history = None
            if not hasattr(owner, "_recent_traces"):
                owner._recent_traces = deque(maxlen=200)
            owner._recent_traces.append(payload)
            logger.info("TRACE " + json.dumps(payload))
            try:
                from bridge.server import bridge

                await bridge.broadcast({"type": "trace", "payload": payload})
            except Exception:  # noqa: BLE001 - Telemetry must never interrupt an answer.
                logger.debug("Trace broadcast unavailable")
