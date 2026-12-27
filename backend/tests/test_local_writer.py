import pytest
from agent import local_writer
from mobile.gateway import ALLOWED
from core import owner_api


def test_no_publishing():
    assert ALLOWED.isdisjoint({"social", "social_admin", "quant_read"})
    with pytest.raises(ValueError):
        owner_api.handle({"page": "social", "body": {"action": "publish"}})


def test_local_only(monkeypatch):
    assert local_writer.routed("post to X")
    assert local_writer.routed("send it", "draft")
    assert not local_writer.routed("HTTP POST request")
    monkeypatch.setattr(local_writer, "generate", lambda *a: {"text": "hello"})
    assert local_writer.draft("tweet").startswith("hello")


def test_external_disabled(monkeypatch):
    monkeypatch.setenv("LENA_EXTERNAL", "1")
    assert "Nothing was posted" in local_writer.draft("tweet")


@pytest.mark.asyncio
async def test_publishing_request_never_enters_tool_loop(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock
    from agent.orchestrator import Orchestrator

    agent = object.__new__(Orchestrator)
    agent.short_memory = MagicMock()
    agent._broadcast_evidence = AsyncMock()
    monkeypatch.setattr(local_writer, "generate", lambda *a: {"text": "Basil"})
    for request in ("Publish this on X", "Go ahead"):
        answer = await agent._process_turn(request)
        assert answer.startswith("Basil") and "Local text only" in answer
        agent._broadcast_evidence.assert_awaited_with([], [])
