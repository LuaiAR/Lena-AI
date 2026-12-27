import importlib
import json
import os
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import pytest_asyncio

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
# Collection imports settings before pytest can inject fixtures.
# Windows runner temp aliases (e.g. 8.3 usernames) resolve to longer paths.
# Canonicalize only the test root. Production link and junction guards stay intact.
tempfile.tempdir = str(Path(tempfile.gettempdir()).resolve(strict=True))
_root = tempfile.TemporaryDirectory()
os.environ.update(
    LENA_DATA_DIR=_root.name,
    ENABLE_RAG="false",
    HF_HUB_OFFLINE="1",
    AUDIO_INPUT_DEVICE="",
    AUDIO_OUTPUT_DEVICE="",
    LENA_VISION="1",
)
for name in ("pyautogui", "sounddevice", "kokoro_onnx", "faster_whisper"):
    try:
        importlib.import_module(name)
    except Exception:  # noqa: BLE001 - Optional native libraries can raise platform-specific exceptions.
        sys.modules[name] = MagicMock()


def pytest_collection_modifyitems(config, items):
    live_llama = False
    try:
        with urllib.request.urlopen(
            "http://127.0.0.1:8080/health", timeout=1
        ) as response:
            live_llama = response.status == 200
    except (urllib.error.URLError, TimeoutError, OSError):
        live_llama = False

    if live_llama:
        return

    skip_live = pytest.mark.skip(reason="live llama-server is not running")
    for item in items:
        if "llama" in item.keywords:
            item.add_marker(skip_live)


@pytest.fixture(scope="session")
def tmp_data_dir():
    return Path(_root.name)


@pytest.fixture
def fake_llama(monkeypatch):
    from core.config import settings

    class Handler(BaseHTTPRequestHandler):
        def reply(self, data, stream=False):
            body = data.encode() if stream else json.dumps(data).encode()
            self.send_response(200)
            self.send_header(
                "Content-Type", "text/event-stream" if stream else "application/json"
            )
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            endpoints = {
                "/health": {"status": "ok"},
                "/props": server.props,
                "/v1/models": {"data": [{"id": "fake"}]},
            }
            if self.path in endpoints:
                return self.reply(endpoints[self.path])
            self.send_error(404)

        def do_POST(self):
            req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/tokenize":
                return self.reply({"tokens": list(range(len(req["content"].split())))})
            if self.path != "/v1/chat/completions":
                return self.send_error(404)
            server.requests.append(req)
            if req.get("stream") and server.reject_stream:
                return self.send_error(400, "stream unsupported")
            system0 = (req.get("messages") or [{}])[0].get("content")
            repair = isinstance(system0, str) and system0.startswith("You repair tool-call arguments")
            if repair:
                item = server.repairs.pop(0) if server.repairs else "No repair available."
            else:
                item = server.script.pop(0) if server.script else "Ready."
            opts = {"content": item} if isinstance(item, str) else dict(item)
            time.sleep(opts.pop("delay", 0))
            timings = opts.pop("timings", {})
            deltas = opts.pop("deltas", None)
            interval = opts.pop("interval", 0)
            usage = opts.pop("usage", {})
            finish = opts.pop("finish", None)
            msg = {"role": "assistant", **opts}
            reason = "tool_calls" if "tool_calls" in msg else "stop"

            def packet(key, value, finish):
                return {
                    "id": "fake",
                    "created": 0,
                    "model": "fake",
                    "timings": timings,
                    "object": "chat.completion.chunk"
                    if key == "delta"
                    else "chat.completion",
                    "choices": [dict(index=0, **{key: value}, finish_reason=finish)],
                }

            if req.get("stream"):
                for i, call in enumerate(msg.get("tool_calls", [])):
                    call.setdefault("index", i)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                try:
                    for i, delta in enumerate(deltas or [msg]):
                        if i:
                            time.sleep(interval)
                        if isinstance(delta, str):
                            delta = {"content":delta}
                        data = packet("delta", delta, None)
                        data.pop("timings")
                        self.wfile.write(("data: " + json.dumps(data) + "\n\n").encode())
                        self.wfile.flush()
                    last = packet("delta", {}, finish or reason)
                    last.pop("timings")
                    self.wfile.write(("data: " + json.dumps(last) + "\n\n").encode())
                    if req.get("stream_options",{}).get("include_usage"):
                        tail = dict(packet("delta", {}, None), choices=[], usage=usage)
                        self.wfile.write(("data: " + json.dumps(tail) + "\n\n").encode())
                    self.wfile.write(b"data: [DONE]\n\n")
                except OSError:
                    server.disconnected.set()
                return
            self.reply(packet("message", msg, reason))

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.props = {"default_generation_settings": {"n_ctx": 16384}, "modalities": {"vision": True}}
        server.script, server.requests, server.repairs = [], [], []
        server.reject_stream = False
        server.disconnected = threading.Event()
        server.url = f"http://127.0.0.1:{server.server_port}"
        monkeypatch.setattr(settings, "LLAMA_BASE_URL", server.url + "/v1")
        thread = threading.Thread(
            target=server.serve_forever, args=(0.02,), daemon=True
        )
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


@pytest_asyncio.fixture
async def brain(fake_llama, monkeypatch):
    from agent import orchestrator
    from skills.registry import SkillRegistry

    monkeypatch.setattr(orchestrator, "skill_registry", SkillRegistry())
    import asyncio
    instance = await asyncio.to_thread(orchestrator.Orchestrator)
    yield instance
    await instance.client.close()


@pytest.fixture(autouse=True)
def offline_request_router(request, monkeypatch):
    """Isolate the extra inference from scripted chat and live model tests."""
    if request.node.get_closest_marker("llama"):
        return
    import httpx
    from agent import intent

    def reply(req):
        msg = {"content": json.dumps({"kind": "request"})}
        return httpx.Response(200, json={"choices": [{"message": msg}]})

    monkeypatch.setattr(intent, "client_for_router",
                        lambda: httpx.AsyncClient(transport=httpx.MockTransport(reply)))
