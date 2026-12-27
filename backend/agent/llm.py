"""Streaming OpenAI-compatible transport. No tool execution happens here."""

import asyncio
import json
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass

from core import trace
from core.config import settings
from core.llm_options import llm_options
from openai import APIStatusError, AsyncOpenAI


@dataclass
class TextDelta:
    text: str


@dataclass
class ReasoningDelta:
    text: str


@dataclass
class ToolCallsReady:
    calls: list[dict]
    truncated: bool = False  # finish_reason=length cut the generation mid tool call


@dataclass
class Done:
    finish_reason: str | None
    usage: dict | None
    timings: dict | None


Event = TextDelta | ReasoningDelta | ToolCallsReady | Done


class ThinkFilter:
    """Retain only an ambiguous tag prefix between chunks."""

    def __init__(self):
        self.pending = ""
        self.depth = 0

    def feed(self, text):
        self.pending += text
        visible = []
        while self.pending:
            before, bracket, rest = self.pending.partition("<")
            if not self.depth:
                visible.append(before)
            self.pending = bracket + rest
            if not bracket:
                break
            tag = re.match(r"<(/?)think\s*>", self.pending, re.IGNORECASE)
            if tag:
                self.depth = max(0, self.depth - 1) if tag[1] else self.depth + 1
                self.pending = self.pending[tag.end() :]
            elif any(
                t.startswith(self.pending.lower().rstrip())
                for t in ("<think>", "</think>")
            ):
                break
            else:
                if not self.depth:
                    visible.append("<")
                self.pending = rest
        return "".join(visible)

    def finish(self):
        tail, self.pending = self.pending, ""
        return "" if self.depth else tail


class _Cancelled(Exception):
    pass


async def _read(operation, stop):
    """Interrupt a stalled connection or SSE read as well as an active one."""
    if stop is None:
        return await operation
    task = asyncio.ensure_future(operation)
    try:
        await asyncio.wait((task, stop), return_when=asyncio.FIRST_COMPLETED)
        if task.done():
            return task.result()
        raise _Cancelled
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


class LLMClient:
    def __init__(self, base_url=None, model=None):
        self.model = model or settings.LLM_MODEL
        self.api = AsyncOpenAI(
            base_url=base_url or settings.LLAMA_BASE_URL,
            api_key="local",
            timeout=120,
            max_retries=0,
        )

    async def close(self):
        await self.api.close()

    async def _open(self, kwargs, stop):
        create = self.api.chat.completions.create
        try:
            return await _read(
                create(**kwargs, stream=True, stream_options={"include_usage": True}),
                stop,
            ), True
        except APIStatusError as exc:
            if exc.status_code not in (400, 405, 422, 501):
                raise
            if "stream_options" in str(exc):
                try:
                    return await _read(create(**kwargs, stream=True), stop), True
                except APIStatusError as retry:
                    if retry.status_code not in (400, 405, 422, 501):
                        raise
            return await _read(create(**kwargs, stream=False), stop), False

    async def stream_chat(
        self, messages, tools, mode, cancel: asyncio.Event | None = None,
        response_format=None,
    ) -> AsyncIterator[Event]:
        if cancel and cancel.is_set():
            return
        kwargs = {"model": self.model, "messages": messages, **llm_options(mode)}
        if tools:
            kwargs.update(tools=tools, tool_choice="auto")
        if response_format:
            kwargs["response_format"] = response_format
        stop = asyncio.create_task(cancel.wait()) if cancel else None
        stream = None
        try:
            trace.mark("request_sent")
            response, streaming = await self._open(kwargs, stop)
            stream = response if streaming else None
            calls = {}
            think = ThinkFilter()
            reason = usage = timings = None
            while not (cancel and cancel.is_set()):
                if streaming:
                    try:
                        chunk = await _read(anext(stream), stop)
                    except StopAsyncIteration:
                        break
                else:
                    chunk = response
                if cancel and cancel.is_set():
                    return
                if chunk.usage:
                    usage = chunk.usage.model_dump(exclude_none=True)
                timings = getattr(chunk, "timings", None) or timings
                if chunk.choices:
                    choice = chunk.choices[0]
                    reason = choice.finish_reason or reason
                    delta = choice.delta if streaming else choice.message
                    if delta:
                        if reasoning := getattr(delta, "reasoning_content", None):
                            yield ReasoningDelta(reasoning)
                        if cancel and cancel.is_set():
                            return
                        if text := think.feed(delta.content or ""):
                            trace.mark("first_token")
                            yield TextDelta(text)
                        for i, part in enumerate(delta.tool_calls or []):
                            trace.mark("first_token")
                            index = part.index if streaming else i
                            call = calls.setdefault(
                                index,
                                {
                                    "id": "",
                                    "type": "function",
                                    "function": {"name": "", "arguments": ""},
                                },
                            )
                            call["id"] += part.id or ""
                            if part.function:
                                call["function"]["name"] += part.function.name or ""
                                call["function"]["arguments"] += (
                                    part.function.arguments or ""
                                )
                if not streaming:
                    break
            if cancel and cancel.is_set():
                return
            if tail := think.finish():
                trace.mark("first_token")
                yield TextDelta(tail)
            if cancel and cancel.is_set():
                return
            if calls:
                truncated = False
                if reason not in ("tool_calls", "stop"):
                    if reason != "length":
                        raise ValueError("Incomplete streamed tool call")
                    # Token-limit truncation is recoverable: keep the calls that
                    # parsed and flag the batch so the orchestrator re-asks.
                    truncated = True
                for call in calls.values():
                    fn = call["function"]
                    try:
                        parsed = json.loads(fn["arguments"])
                    except (ValueError, RecursionError):
                        continue
                    if isinstance(parsed, dict):
                        fn["arguments"] = parsed
                yield ToolCallsReady([calls[i] for i in sorted(calls)], truncated=truncated)
            if not (cancel and cancel.is_set()):
                yield Done(reason, usage, timings)
        except _Cancelled:
            return
        finally:
            if stop:
                stop.cancel()
                await asyncio.gather(stop, return_exceptions=True)
            if stream is not None:
                await stream.close()
