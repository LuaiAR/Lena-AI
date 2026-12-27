import asyncio
import base64
import time
from unittest.mock import AsyncMock, Mock

import pytest
from mobile.gateway import History, until_disconnect
from mobile.routes import Routes
from skills.approval import Broker, phone_origin

DEVICE = "a" * 64


@pytest.mark.asyncio
@pytest.mark.parametrize("voice", [True, False])
async def test_phone_and_desktop_share_context(brain, monkeypatch, tmp_path, voice):
    route = Routes(tmp_path, tmp_path, "")
    route.brain = brain
    history = History()
    history.sync = history.shared = True
    send = AsyncMock()
    seen = []

    async def capture(text):
        seen.append((text, phone_origin.get(), brain._delivery.io.spoken))
        brain.short_memory.add("user", text)
        brain.short_memory.add("assistant", "Received.")
        await brain._delivery.emit("Received.")
        return "Received."

    monkeypatch.setattr(brain, "_capture_turn", capture)
    monkeypatch.setattr("mobile.decision.decide", AsyncMock(return_value=None))
    await brain.process("Desktop context")
    body = {"text": "Phone follow-up", "phoneAction": "a" * 36}
    if voice:
        route.warm_models = Mock()
        route.decode = Mock(return_value=body["text"])
        route.say = AsyncMock()
        body.update(start=True, end=True, pcm=base64.b64encode(bytes(3200)).decode())
    await route(DEVICE, "voice" if voice else "chat", body, history, send)
    await brain.process("Desktop follow-up")
    assert seen == [("Desktop context", "", False), ("Phone follow-up", DEVICE[-8:], voice),
                    ("Desktop follow-up", "", False)]
    assert "Phone follow-up" in str(brain.short_memory.get_messages())
    assert not history
    assert [call.args[0] for call in send.await_args_list][-2:] == [{"delta": "Received."}, {"done": True}]
    if voice:
        route.say.assert_awaited_once()


@pytest.mark.asyncio
async def test_disconnect_or_revocation_stops_work():
    ws = Mock(wait_closed=asyncio.Event().wait, close=AsyncMock())
    terminated = asyncio.Event()

    async def work():
        try:
            await asyncio.Event().wait()
        finally:
            terminated.set()

    await until_disconnect(ws, work(), asyncio.sleep(.01))
    assert terminated.is_set()
    ws.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_phone_approval_is_manual_once():
    owner = Broker()
    req = Mock(tool="read_file", expires_at=time.time()+60, from_phone=True, offer_session_allow=True)
    owner.pending["id"] = req, asyncio.get_running_loop().create_future()
    assert not owner.respond("id", "allow_session")
    assert not owner.respond("id", "allow_once", "voice")
    assert owner.respond("id", "allow_once", "modal")
    assert not owner.respond("id", "allow_once", "modal")


def test_grants_are_protected(tmp_path, monkeypatch):
    from skills.protection import check_edit
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    with pytest.raises(PermissionError):
        check_edit(tmp_path / "LenaMobile" / (DEVICE + ".json"))


@pytest.mark.asyncio
async def test_public_research_uses_model_query(brain, fake_llama, monkeypatch):
    import json
    from agent import intent
    from skills.web_search import WebSearchSkill
    from skills.base import SkillResult, SkillResultStatus

    monkeypatch.setattr(intent, "assess", AsyncMock(return_value="research"))
    search = Mock(return_value=SkillResult(status=SkillResultStatus.SUCCESS,
                                          message="Found a result", data={"results": [{"title": "Public update"}]}))
    monkeypatch.setattr(WebSearchSkill, "_search_web", search)
    fake_llama.script.extend([{"tool_calls": [{"type": "function", "id": "lookup",
        "function": {"name": "search_web", "arguments": json.dumps({"query": "public update"})}}]},
        "Public update."])
    await brain.process("What changed in the public announcement today?")
    search.assert_called_once()
    assert search.call_args.args[0] == "public update"
    offered = [{t["function"]["name"] for t in r.get("tools", [])} for r in fake_llama.requests if r.get("tools")]
    assert offered[0] == {"search_web"}
    assert all(group <= {"search_web", "fetch_webpage", "get_datetime"} for group in offered)


def test_transient_search_outage(monkeypatch):
    from skills import web_search
    client = Mock()
    from unittest.mock import MagicMock
    connection = MagicMock()
    connection.return_value.__enter__.return_value = client
    monkeypatch.setattr(web_search, "DDGS", connection)
    client.text.side_effect = [TimeoutError(), [{"title": "a"}]]
    skill = web_search.WebSearchSkill()
    assert skill._search_web("query").data["results"][0]["title"] == "a"
    assert client.text.call_count == 2
    client.text.side_effect = [TimeoutError(), TimeoutError()]
    with pytest.raises(TimeoutError):
        skill._search_web("other")
    assert client.text.call_count == 4
