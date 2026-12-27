import asyncio
import json

import pytest
from mobile.exchange import exchange
from mobile.gateway import until_disconnect

from mobile import jobs


def test_mobile_crash(tmp_path, monkeypatch):
    device = "b" * 64
    ticket = exchange(tmp_path, device, "upload", {"text": "one two"})["ticket"]
    with monkeypatch.context() as m:

        def fail(*args):
            raise OSError()

        m.setattr(jobs, "analyze", fail)
        with pytest.raises(OSError):
            jobs.submit(tmp_path, device, ticket)
    assert jobs.recover(tmp_path)["blocked"] == 1
    (tmp_path / (device + ".json")).write_text(
        json.dumps(["analyze"]), encoding="utf-8"
    )
    assert jobs.recover(tmp_path)["done"] == 1
    assert jobs.recover(tmp_path)["done"] == 0
    assert jobs.submit(tmp_path, device, ticket)["words"] == 2
    assert jobs.status(tmp_path, device)[0]["state"] == "completed"


@pytest.mark.asyncio
async def test_mobile_cancel():
    closed = asyncio.Event()
    started = asyncio.Event()

    class Socket:
        async def wait_closed(self):
            await started.wait()

    async def chat():
        try:
            started.set()
            await asyncio.sleep(30)
        finally:
            closed.set()

    await asyncio.wait_for(until_disconnect(Socket(), chat()), 1)
    assert closed.is_set()


@pytest.mark.asyncio
async def test_mobile_voice_start(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock, Mock

    from mobile.gateway import History
    from mobile.routes import Routes

    route = Routes(tmp_path, tmp_path, "test")
    init = Mock()
    monkeypatch.setattr(route, "warm_models", init)
    for _ in range(2):
        await route(
            "device", "voice", {"start": True, "pcm": "AAA="}, History(), AsyncMock()
        )
    await route.warmup
    init.assert_called_once_with()


@pytest.mark.asyncio
async def test_mobile_private_draft(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    import httpx
    from mobile.gateway import History
    from mobile.routes import Routes

    factory = httpx.AsyncClient

    def reply(req):
        assert b"private chat" not in req.content
        assert b"Telegram" in req.content
        return httpx.Response(
            200, text='data: {"choices":[{"delta":{"content":"draft"}}]}\n'
        )

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: factory(transport=httpx.MockTransport(reply), **kw),
    )
    route = Routes(tmp_path, tmp_path, "test")
    send = AsyncMock()
    history = History([{"role": "user", "content": "private chat"}])
    await route(
        "device", "drafts", {"text": "brief", "platform": "Telegram"}, history, send
    )
    assert [call.args[0] for call in send.await_args_list] == [
        {"draft": "draft"},
        {"draftDone": True},
    ]
    assert len(history) == 1


def test_mobile_activity(tmp_path):
    from mobile.gateway import Gateway

    g = Gateway(tmp_path, None)
    g.audit("mine", "device")
    g.audit("other", "tasks")
    assert [r["operation"] for r in g.activity("mine")] == ["device"]
    assert jobs.status(tmp_path, "f" * 64) == []
    with pytest.raises(ValueError):
        jobs.status(tmp_path, "../")
