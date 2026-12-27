import asyncio
import json
from unittest.mock import AsyncMock, Mock, patch

import pytest
from bridge.server import BridgeServer
from core import turns_db
from skills import approval


class Socket:
    def __init__(self):
        self.inbox = asyncio.Queue()
        self.outbox = asyncio.Queue()

    def __aiter__(self):
        return self

    async def __anext__(self):
        item = await self.inbox.get()
        if item is None:
            raise StopAsyncIteration
        return json.dumps(item)

    async def send(self, data):
        await self.outbox.put(json.loads(data))

    async def receive(self, kind):
        async with asyncio.timeout(4):
            while True:
                item = await self.outbox.get()
                if item["type"] == kind:
                    return item


@pytest.mark.asyncio
async def test_protocol(tmp_path, monkeypatch):
    server = BridgeServer()
    monkeypatch.setattr("bridge.server.bridge", server)
    monkeypatch.setattr(approval, "broker", approval.Broker())
    db = turns_db.TurnsDB(tmp_path)
    monkeypatch.setattr(turns_db, "history", db.history)
    for i in range(3):
        db.add_turn("session", str(i), "ok", [], {})
    socket = Socket()
    job = asyncio.create_task(server._handler(socket))
    other = Socket()
    server.clients.add(other)
    slow, mic, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def handle(data):
        if data["type"] == "chat_message":
            slow.set()
            await release.wait()
        if data["type"] == "toggle_mic":
            mic.set()

    server.on_message = handle
    try:
        await socket.receive("mic_state")
        await socket.inbox.put({"type":"chat_message"})
        await asyncio.wait_for(slow.wait(), 1)
        await socket.inbox.put({"type":"toggle_mic"})
        await asyncio.wait_for(mic.wait(), 1)
        await socket.inbox.put({"type":"history_request","limit":2})
        page = await socket.receive("history")
        assert [row["id"] for row in page["turns"]] == [3,2] and page["has_more"]
        await socket.inbox.put({"type":"history_request","before_id":2})
        page = await socket.receive("history")
        assert [row["id"] for row in page["turns"]] == [1] and not page["has_more"]
        assert other.outbox.empty()
        ask = asyncio.create_task(approval.approve(None,"delete_path",{"path":"example"}))
        req = await socket.receive("approval.request")
        await socket.inbox.put({"type":"approval.response","id":req["id"],"decision":"allow_once"})
        assert await asyncio.wait_for(ask,1)
        resolved = await socket.receive("approval.resolved")
        assert resolved["id"] == req["id"] and resolved["decision"] == "allow_once"
        assert (await socket.receive("approval.closed"))["id"] == req["id"]
    finally:
        release.set()
        await socket.inbox.put(None)
        await job
        db.close()


@pytest.mark.asyncio
async def test_cancel_speech(brain, fake_llama, monkeypatch):
    from contextlib import asynccontextmanager
    from main import voice_loop

    server = BridgeServer()
    server.start = AsyncMock()
    monkeypatch.setattr("bridge.server.bridge", server)
    socket = Socket()
    fake_llama.script.append({"deltas":["One ", "Two."],"interval":1})
    pipeline = Mock()
    stopped = asyncio.Event()

    @asynccontextmanager
    async def speech_stream(cancel):
        yield lambda text: None
        assert cancel.is_set()
        stopped.set()

    async def run():
        task = asyncio.create_task(server._handler(socket))
        try:
            await socket.inbox.put({"type":"chat_message","text":"Write a poem.","speak":True})
            first = await socket.receive("reply.delta")
            assert server.activity["id"] == first["id"]
            for action in ("pause", "resume", "quiet"):
                await socket.inbox.put({"type":"turn.control","action":action,"id":first["id"]})
                assert (await socket.receive("turn.control"))["action"] == action
                assert server.activity["paused"] == (action == "pause")
            await socket.inbox.put({"type":"chat_cancel"})
            done = await socket.receive("reply.done")
            assert done["text"] == "One " and done["id"] == first["id"]
            await asyncio.wait_for(stopped.wait(),1)
            state = await socket.receive("state")
            assert state["state"] == "interrupted" and state["id"] == done["id"]
            await socket.receive("trace")
            assert server.activity is None
        finally:
            await socket.inbox.put(None)
            await task

    pipeline.run_loop = run
    pipeline.speech_stream = speech_stream
    with patch("voice.pipeline.VoicePipeline",return_value=pipeline), patch("bridge.snapshots.Snapshots") as snapshots:
        snapshots.return_value.watch.run = AsyncMock()
        await voice_loop(brain)

@pytest.mark.asyncio
async def test_optional_token(tmp_path, monkeypatch):
    import websockets
    from core.config import settings
    from skills.protection import credential, check_edit
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path)
    monkeypatch.setattr(settings, "BRIDGE_REQUIRE_TOKEN", True)
    server = BridgeServer(port=0)
    previous = None
    for _ in range(2):
        await server.start()
        try:
            path = tmp_path / "bridge_token"
            token = path.read_text(encoding="utf-8")
            assert len(token) == 32 and token != previous
            assert credential(path)
            with pytest.raises(PermissionError):
                check_edit(path)
            url = f"ws://127.0.0.1:{server._server.sockets[0].getsockname()[1]}"
            origin = "http://localhost:1420"
            for suffix in ("", "?token=" + (previous or "wrong")):
                async with websockets.connect(url + suffix, origin=origin) as ws:
                    with pytest.raises(websockets.exceptions.ConnectionClosedError):
                        await ws.recv()
                    assert ws.close_code == 1008
            async with websockets.connect(url + "?token=" + token, origin=origin) as ws:
                assert json.loads(await ws.recv())["type"] == "state"
            previous = token
        finally:
            await server.stop()
