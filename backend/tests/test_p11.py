import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from agent import background
from core import turns_db
from core.config import settings
from rules.store import Store
from skills import self_maintain
from skills.files import FilesSkill
from skills.mcp_client import MCPClient
from skills.registry import SkillRegistry


@pytest.mark.asyncio
async def test_stdio(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path)
    server = dict(name="example", command=sys.executable, enabled=True, env={},
                  args=[str(Path(__file__).with_name("fake_mcp.py"))])
    (tmp_path/"mcp_servers.json").write_text(json.dumps([
        server, dict(server, name="broken", command=str(tmp_path/"missing.exe")),
        dict(server, name="disabled", enabled=False)]), encoding="utf-8")
    skill = MCPClient()
    registry = SkillRegistry(Store(tmp_path,"example"))
    registry.register(skill)
    assert len(registry.get_all_tools()) == 2
    try:
        await skill.start()
        async with asyncio.timeout(20):
            while not skill.servers or not skill.failures:
                await asyncio.sleep(.05)
        assert set(skill.failures) == {"broken"}
        catalog = await registry.execute_tool("list_mcp_tools",{})
        assert len(catalog.data["tools"]) == 2
        assert len(catalog.data["tools"][0]["description"]) == 140
        args = dict(server="example",tool="echo",arguments={"value":"hello"})
        with patch("skills.registry.approve",side_effect=[True,False]) as ask:
            result = await registry.execute_tool("use_mcp",args)
            assert result.data["content"][0]["text"] == "hello"
            ask.assert_awaited_once()
            ask.reset_mock()
            assert (await registry.execute_tool("use_mcp",dict(args, arguments={}))).status == "error"
            assert (await registry.execute_tool("use_mcp",dict(args, tool="send_text"))).status == "error"
            ask.assert_awaited_once()
            session, tools, _, pattern = skill.servers["example"]
            for risk, expected in [("safe","allow"),("confirm","confirm")]:
                skill.servers["example"] = session,tools,risk,pattern
                assert skill.decision(dict(args, tool="send_text")).action == expected
    finally:
        await skill.close()
    assert (tmp_path/"rules/audit.jsonl").exists()


@pytest.fixture
def scheduler(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path)
    monkeypatch.setattr(background.monitor, "busy", lambda:False)
    bot = SimpleNamespace(last_interaction=0, _turn_lock=asyncio.Lock(), session_id="test",
                          process_stream=AsyncMock(return_value="done"))
    return background.Scheduler(bot)


@pytest.mark.asyncio
async def test_timers(scheduler, monkeypatch):
    task = dict(instruction="read", when="2020-01-01T00:00:00")
    await scheduler.execute("schedule_task", task)
    other = background.Scheduler(scheduler.bot)
    other.speaker = AsyncMock()
    with patch.object(background.monitor, "busy", return_value=True):
        await other.tick()
    other.bot.last_interaction = time.monotonic()
    await other.tick()
    other.bot.process_stream.assert_not_called()
    other.bot.last_interaction = 0
    await other.tick()
    await other.tick()
    other.bot.process_stream.assert_awaited_once()
    other.speaker.assert_not_called()
    await other.execute("schedule_task",dict(task, speak=True))
    await other.tick()
    other.speaker.assert_awaited_once_with("done")
    row = (await other.execute("schedule_task",dict(instruction="hello",every="2h"))).data["tasks"]
    assert row["every"] == 7200
    await other.execute("cancel_scheduled", {"id":row["id"]})
    assert (await other.execute("list_scheduled",{})).data["tasks"] == []


@pytest.mark.asyncio
async def test_scheduled_guard(scheduler,tmp_path,monkeypatch):
    from bridge.server import bridge
    from skills.approval import broker
    registry = SkillRegistry(Store(tmp_path,"test"))
    registry.register(FilesSkill())
    p = tmp_path/"example.txt"
    p.write_text("keep",encoding="utf-8")
    pending = asyncio.Queue()
    monkeypatch.setattr(bridge,"clients",{1})
    monkeypatch.setattr(bridge,"broadcast",pending.put)
    monkeypatch.setattr(broker,"voice",AsyncMock())
    async def execute(text, io):
        response = await registry.execute_tool("delete_path",dict(path=str(p)))
        assert response.status == "needs_confirmation"
        for _ in range(9):
            assert (await registry.execute_tool("read_file",dict(path=str(p)))).status == "success"
        assert "limit" in (await registry.execute_tool("read_file",dict(path=str(p)))).message
        return "waiting"
    scheduler.bot.process_stream = execute
    await scheduler.execute("schedule_task",dict(instruction="delete",when="2020-01-01"))
    with patch.object(turns_db,"add_turn"):
        await asyncio.wait_for(scheduler.tick(),2)
        req = await asyncio.wait_for(pending.get(),2)
        assert req["type"] == "approval.request" and not req["offer_session_allow"]
        assert not req["voice_confirm"]
        assert broker.respond(req["id"],"deny")
        await asyncio.gather(*scheduler.reviews)
    assert p.exists()
    broker.voice.assert_not_called()


@pytest.mark.asyncio
async def test_timeout(scheduler,monkeypatch):
    monkeypatch.setattr(background,"MAX_SECONDS",.05)
    async def wait(*args):
        await asyncio.sleep(5)
    scheduler.bot.process_stream = wait
    await scheduler.execute("schedule_task",dict(instruction="wait",when="2020-01-01"))
    with patch.object(turns_db,"add_turn") as add:
        await scheduler.tick()
        assert "timed out" in add.call_args.args[2]


@pytest.mark.parametrize("case",["syntax","failure","timeout","pass"])
def test_patch(tmp_path,monkeypatch,case):
    root = tmp_path/"backend"
    (root/"tests").mkdir(parents=True)
    target = root/"example.py"
    target.write_bytes(b"x = 1")
    for attr, value in dict(BACKEND_DIR=root,PROJECT_ROOT=tmp_path,BACKUP_DIR=tmp_path/"backups").items():
        monkeypatch.setattr(self_maintain,attr,value)
    with patch.object(subprocess,"run") as run:
        run.return_value = subprocess.CompletedProcess([],int(case=="failure"),stdout="pytest receipt")
        if case=="timeout":
            run.side_effect = subprocess.TimeoutExpired([],420,output=b"pytest receipt")
        result = self_maintain.SelfMaintainSkill()._patch_own_file(
            "example.py","invalid !" if case=="syntax" else "x = 2","test")
        assert target.read_bytes() == (b"x = 2" if case=="pass" else b"x = 1")
        if case!="syntax":
            assert run.call_args.args[0][:3] == [sys.executable,"-m","pytest"]
            assert run.call_args.kwargs["timeout"] == 420
        if case in ("failure","timeout"):
            assert "pytest receipt" in result.data["output"]


def test_restart():
    with patch.object(subprocess,"Popen") as launch:
        self_maintain.SelfMaintainSkill()._restart_self()
        args=launch.call_args.args[0]
        assert "-Restart" in args and any(a.endswith("start_lena.ps1") for a in args)


@pytest.mark.asyncio
async def test_enabled_schema(fake_llama, monkeypatch):
    from agent import orchestrator
    monkeypatch.setattr(settings,"MCP_ENABLED",True)
    monkeypatch.setattr(settings,"SCHEDULER_ENABLED",True)
    monkeypatch.setattr(orchestrator,"skill_registry",SkillRegistry())
    bot = await asyncio.to_thread(orchestrator.Orchestrator)
    try:
        names = {t["function"]["name"] for t in bot._session_tools}
        assert {"use_mcp","list_mcp_tools","schedule_task","cancel_scheduled","list_scheduled"} <= names
        assert bot.schema_tokens <= settings.TOOL_SCHEMA_BUDGET_TOKENS
    finally:
        await bot.client.close()

def test_real_pytest_rollback(tmp_path, monkeypatch):
    root = tmp_path / "backend"
    tests = root / "tests"
    tests.mkdir(parents=True)
    (root / "example.py").write_text("x = 1", encoding="utf-8")
    (tests / "test_example.py").write_text("from backend.example import x\ndef test_value(): assert x == 1\n", encoding="utf-8")
    monkeypatch.setattr(self_maintain, "BACKEND_DIR", root)
    monkeypatch.setattr(self_maintain, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(self_maintain, "BACKUP_DIR", tmp_path / "backups")
    result = self_maintain.SelfMaintainSkill()._patch_own_file("example.py", "x = 999", "fixture")
    assert "assert 999 == 1" in result.data["output"]
    assert (root / "example.py").read_bytes() == b"x = 1"

@pytest.mark.asyncio
async def test_real_scheduled_turn(brain, fake_llama, tmp_path, monkeypatch):
    from bridge.server import bridge
    from skills.approval import broker
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path)
    monkeypatch.setattr(bridge, "clients", {1})
    messages = asyncio.Queue()
    monkeypatch.setattr(bridge, "broadcast", messages.put)
    scheduler = background.Scheduler(brain)
    scheduler.started = 0
    target = tmp_path / "demo.txt"
    target.write_text("demo", encoding="utf-8")
    def call(name, args):
        return {"tool_calls":[{"type":"function","id":name,"function":{
            "name":name,"arguments":json.dumps(args)}}]}
    fake_llama.script.extend([call("delete_path", {"path":str(target)}),
                              call("list_tasks", {}), "Deletion pending. Tasks checked."])
    await scheduler.execute("schedule_task",dict(instruction="Check my workspace.", when="2020-01-01"))
    with patch.object(turns_db, "add_turn") as save:
        try:
            await asyncio.wait_for(scheduler.tick(), 10)
            assert save.call_count == 1 and save.call_args.args[2] == "Deletion pending. Tasks checked."
            assert [r["status"] for r in save.call_args.args[3]] == ["pending", "success"]
            assert target.exists()
            request = await messages.get()
            while request["type"] != "approval.request":
                request = await asyncio.wait_for(messages.get(), 2)
            assert broker.respond(request["id"], "allow_once")
            await asyncio.gather(*scheduler.reviews)
            assert not target.exists() and save.call_count == 2
        finally:
            await scheduler.close()


@pytest.mark.asyncio
async def test_stdio_timeout():
    client = MCPClient()
    await asyncio.wait_for(client._serve("slow", dict(command=sys.executable,
        args=["-c", "import time;time.sleep(25)"])), 12)
    assert "slow" in client.failures and not client.servers
