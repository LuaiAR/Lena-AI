import asyncio
import json
import time
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from agent import intent
from bridge import model_catalog
from core.config import settings
from mobile.gateway import History
from mobile.launcher import app_request
from mobile.routes import Routes
from skills.approval import Broker
from skills.policy import owner_reason


def supervisor():
    spec = spec_from_file_location("model_supervisor", Path(__file__).parents[2] / "scripts/supervise.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.asyncio
async def test_model_required_for_fast_turn(brain, monkeypatch):
    classify = AsyncMock(return_value=None)
    execute = AsyncMock()
    monkeypatch.setattr(intent, "assess", classify)
    monkeypatch.setattr(brain, "_capture_turn", execute)
    assert await brain.process("what time is it") == intent.UNAVAILABLE
    classify.assert_awaited_once_with("what time is it")
    classify.return_value = "spending"
    assert await brain.process("buy this") == intent.MANUAL
    execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_malformed_result_retry_and_stop(monkeypatch):
    calls = []

    def invalid(req):
        calls.append(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "not JSON"}}]})

    monkeypatch.setattr(intent, "client_for_router",
                        lambda: httpx.AsyncClient(transport=httpx.MockTransport(invalid)))
    assert await intent.assess("Run a task") is None
    assert len(calls) == 2
    assert all(c["model"] == settings.LLM_MODEL for c in calls)


@pytest.mark.asyncio
async def test_phone_never_launches_on_failed_decision(monkeypatch, tmp_path):
    monkeypatch.setattr(intent, "assess", AsyncMock(return_value=None))
    send = AsyncMock()
    await Routes(tmp_path, tmp_path, "")("dev", "chat", {"text": "Open X",
        "phoneAction": "b" * 36}, History(), send)
    assert not any("phoneAction" in c.args[0] for c in send.await_args_list)


@pytest.mark.parametrize("success", [True, False])
def test_managed_change_or_rollback(monkeypatch, tmp_path, success):
    app = supervisor()
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path)
    monkeypatch.setattr(app, "log", Mock())
    monkeypatch.setenv("LENA_MODEL_NOTICE", "")
    model_catalog.save_choice("pending.json", "new")
    model_catalog.save_choice("active.json", "old")
    previous, other = dict(display="old"), dict(display="new")
    old, candidate, restored = [Mock() for _ in range(3)]
    for process in (old, candidate, restored):
        process.poll.return_value = None
    monkeypatch.setattr(app, "profile", lambda key: other)
    monkeypatch.setattr(app, "start_desktop_server", Mock(side_effect=[candidate, restored]))
    monkeypatch.setattr(app, "smoke", Mock(side_effect=None if success else ValueError()))
    proc, active = app.switch(old, previous, tmp_path/"stop")
    old.terminate.assert_called_once()
    assert proc is (candidate if success else restored)
    assert active == (other if success else previous)
    assert candidate.terminate.called != success
    assert model_catalog.read_choice("active.json") == active["display"]
    assert model_catalog.read_choice("pending.json") is None


@pytest.mark.asyncio
async def test_execution_consent_is_single_and_manual():
    owner = Broker()
    future = asyncio.get_running_loop().create_future()
    req = Mock(tool="run_shell", expires_at=time.time()+30, offer_session_allow=True)
    owner.pending["key"] = req, future
    assert not owner.respond("key", "allow_session")
    assert not owner.respond("key", "allow_once", "voice")
    assert owner.respond("key", "allow_once", "modal")
    assert not owner.respond("key", "allow_once", "modal")


def test_owner_controls_and_mobile_modes():
    for tool in ("use_mcp", "mouse_click", "send_email", "start_process", "run_shell"):
        assert owner_reason(tool, {})
    assert owner_reason("open_app_or_url", {"target": "https://example.org"})
    assert not owner_reason("list_tasks", {})
    assert app_request("Search YouTube for gardening") == {
        "app": "YouTube", "kind": "launchApp", "mode": "search", "query": "gardening"}
    assert app_request("Open settings for Gmail")["mode"] == "settings"
    assert app_request("Don't search YouTube for gardening") is None


def test_scheduled_outage_is_bounded(tmp_path, monkeypatch):
    from agent.background import Scheduler
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path)
    scheduler = Scheduler(Mock())
    scheduler.path.write_text("[]")
    row = dict(id="sample", every=None, instruction="Review calendar")
    scheduler._retry_unstarted(row)
    scheduler._retry_unstarted(row)
    saved, = json.loads(scheduler.path.read_bytes())
    assert saved["model_retries"] == 1 and saved["next"] > time.time()
    scheduler.path.write_text("[]")
    scheduler._retry_unstarted(dict(row, model_retries=3))
    assert json.loads(scheduler.path.read_bytes()) == []


@pytest.mark.asyncio
async def test_scheduler_never_replays_matching_reply(tmp_path, monkeypatch):
    from agent import background, missions
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path)
    monkeypatch.setattr(missions, "paused", lambda: False)
    bot = Mock(process_stream=AsyncMock(return_value=intent.UNAVAILABLE))
    scheduler = background.Scheduler(bot)
    scheduler.path.write_text("[]")
    scheduler.idle = lambda: True
    row = dict(id="sample", speak=False, instruction="Check calendar")
    scheduler._change = Mock(return_value=row)
    scheduler._retry_unstarted = Mock()
    await scheduler.tick()
    scheduler._retry_unstarted.assert_not_called()
    bot.process_stream.side_effect = background.PreflightUnavailable
    await scheduler.tick()
    scheduler._retry_unstarted.assert_called_once_with(row)
