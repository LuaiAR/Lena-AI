import asyncio
import json
from unittest.mock import AsyncMock, patch

import pytest
from agent import orchestrator
from bridge.activity import Timeline
from bridge.server import BridgeServer
from core import turns_db
from skills.base import SkillResult, SkillResultStatus as Status


def result(status, message, **data):
    return SkillResult(status=status, message=message, data=data)


@pytest.mark.asyncio
async def test_recovery_and_redaction(tmp_path):
    events = []
    server = BridgeServer()
    async def emit(msg):
        events.append(msg)
        await server.broadcast(msg)
    await server.broadcast(dict(type="turn.started", id="a"))
    timeline = Timeline("a")
    registry = AsyncMock()
    registry.execute_tool.side_effect = [
        result(Status.ERROR, "Exit code 1", returncode=1,
               stderr="password=myprivateword\nModuleNotFoundError: confidential"),
        result(Status.SUCCESS, "Exit code 0", returncode=0, stdout="confidential"),
        result(Status.ERROR, "File not found: private", content="confidential"),
        result(Status.ERROR, "File not found: missing", content="confidential")]
    with patch("bridge.activity.publish", side_effect=emit):
        for _ in range(2):
            await timeline.execute(registry, "run_python", {"code":"print('confidential')"})
        await timeline.execute(registry, "read_file", {"path":"C:/.env"})
        await timeline.execute(registry, "get_file_info", {"path":"demo.txt"})
    assert len(events)==8 and events[0]["step"]["status"]=="running"
    rows=server.activity["steps"]
    assert rows==timeline.rows
    assert rows[0]["exit_code"]==1 and "import" in rows[0]["detail"]
    assert rows[1]["recovered"] and rows[1]["retry_of"]==1
    assert "retry_id" not in rows[0] and "retry_id" not in rows[2]
    assert rows[-1]["retry_id"] in timeline.retry
    for private in ("confidential", "password", ".env", "myprivateword"):
        assert private not in json.dumps(events)
    db=turns_db.TurnsDB(tmp_path)
    try:
        db.add_turn("s","request","answer",rows,{})
        saved=db.history()[0]["receipts"]
        assert saved[1]["recovered"] and saved[0]["ms"]>=0
        assert "retry_id" not in saved[-1]
    finally:
        db.close()


@pytest.mark.asyncio
async def test_retry_read_one_shot(brain):
    brain._timeline = Timeline("old")
    registry = orchestrator.skill_registry
    with patch.object(registry, "execute_tool", new_callable=AsyncMock,
                      side_effect=[result(Status.ERROR,"File not found: test"),
                                   result(Status.SUCCESS,"ok",content="hidden")]) as dispatch:
        await brain._timeline.execute(registry, "read_file", {"path":"demo.txt"})
        nonce = brain._timeline.rows[0]["retry_id"]
        assert not await brain.retry_read("another",nonce)
        with patch("core.turns_db.add_turn") as save:
            done = await asyncio.gather(brain.retry_read("old",nonce),brain.retry_read("old",nonce))
            assert sum(done)==1
            save.assert_called_once()
            assert "hidden" not in str(save.call_args)
        assert dispatch.await_count == 2
        dispatch.assert_awaited_with("read_file", {"path":"demo.txt"})
        assert brain.latest_evidence["receipts"][0]["recovered"]


@pytest.mark.asyncio
async def test_reporting_failure_not_reexecuted():
    timeline = Timeline("demo")
    registry = AsyncMock()
    registry.execute_tool.return_value = result(Status.SUCCESS,"ok")
    with patch("bridge.server.bridge.broadcast",side_effect=RuntimeError):
        await timeline.execute(registry, "write_file", {"path":"demo","content":"value"})
    assert timeline.rows[0]["status"] == "success"
    registry.execute_tool.assert_awaited_once()
