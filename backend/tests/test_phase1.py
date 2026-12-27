"""From backend: python -B -m unittest discover -s tests -p test_phase1.py"""
import asyncio
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from agent import orchestrator as agent
from skills.approval import _ask, needs_approval
from skills.registry import SkillRegistry
from skills.files import FilesSkill
from skills.base import SkillResult, SkillResultStatus as Status
from memory.short_term import ShortTermMemory


class Permissions(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from rules.store import Store
        isolated = Store(Path(self.enterContext(tempfile.TemporaryDirectory())), "test")
        self.registry = SkillRegistry(isolated)
        self.registry.register(FilesSkill())

    async def test_delete_requires_local_approval_every_time(self):
        with tempfile.TemporaryDirectory() as tmp, patch("skills.registry.approve", new_callable=AsyncMock) as ask:
            from core.config import settings
            self.enterContext(patch.object(settings, "DATA_DIR", Path(tmp) / "data"))
            p = Path(tmp) / "test.txt"
            p.write_text("sample")
            ask.side_effect = [False, True]
            args = {"path": str(p), "confirmed": True}
            result = await self.registry.execute_tool("delete_path", args)
            self.assertEqual(result.status, Status.ERROR)
            self.assertTrue(p.exists())
            result = await self.registry.execute_tool("delete_path", args)
            self.assertEqual(result.status, Status.SUCCESS)
            self.assertFalse(p.exists())
            self.assertEqual(ask.await_count, 2)

    async def test_local_read_and_bad_flag(self):
        with patch("skills.registry.approve", new_callable=AsyncMock) as ask:
            r = await self.registry.execute_tool("get_file_info", {"path": __file__})
            self.assertEqual(r.status, Status.SUCCESS)
            r = await self.registry.execute_tool("delete_path", {"path": "nonexistent-test-path", "recursive": "false"})
            self.assertEqual(r.status, Status.ERROR)
            ask.assert_not_awaited()

    def test_destructive_only_policy(self):
        self.assertTrue(needs_approval(FilesSkill(), "delete_path"))
        self.assertTrue(needs_approval(FilesSkill(), "write_file", {"path": __file__}))
        self.assertFalse(needs_approval(FilesSkill(), "read_file"))
        self.assertFalse(needs_approval(FilesSkill(), "future_tool"))
        self.assertFalse(needs_approval(Mock(), "run_command", {"command": "echo hello"}))
        self.assertTrue(needs_approval(Mock(), "run_command", {"command": "del /s example.txt"}))

    def test_dialog_errors_deny(self):
        for exc in [OSError(), subprocess.TimeoutExpired("dialog", 125)]:
            with patch("skills.approval.subprocess.run", side_effect=exc):
                self.assertFalse(_ask(b"{}"))
        with patch("skills.approval.subprocess.run", return_value=Mock(returncode=0, stdout=b"")):
            self.assertFalse(_ask(b"{}"))


class Turns(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.bot = agent.Orchestrator.__new__(agent.Orchestrator)
        self.bot._turn_lock = asyncio.Lock()
        self.bot.short_memory = ShortTermMemory()
        self.bot.long_memory = Mock()
        self.bot.long_memory.search.return_value = []
        self.bot.stable_system_prompt = "Test"
        self.bot.desktop_path = "test"
        self.bot._broadcast_evidence = AsyncMock()
        self.bot._chat_call = AsyncMock()
        self.call = {"function": {"name": "test", "arguments": "{}"}}
        reg = patch.object(agent, "skill_registry")
        self.reg = reg.start()
        self.addCleanup(reg.stop)
        self.reg.execute_tool = AsyncMock()

    async def test_once(self):
        self.bot._chat_call.return_value = {"message": {"content": "Hi"}}
        self.assertEqual(await self.bot.process("Hello"), "Hi")
        messages = self.bot._chat_call.call_args.args[0]
        self.assertEqual([m["content"].split("\nCurrent user request:\n")[-1] for m in messages if m["role"]=="user"], ["Hello"])

    async def test_failure_stops_batch(self):
        self.bot._chat_call.return_value = {"message": {"tool_calls": [self.call, self.call]}}
        self.reg.execute_tool.return_value = SkillResult(status=Status.ERROR, message="Cancelled")
        self.assertIn("Cancelled", await self.bot.process("run"))
        self.reg.execute_tool.assert_awaited_once()

    async def test_invalid_json_does_not_run(self):
        self.call["function"]["arguments"] = "{"
        self.bot._chat_call.return_value = {"message": {"tool_calls": [self.call]}}
        self.assertIn("Invalid", await self.bot.process("run"))
        self.reg.execute_tool.assert_not_awaited()

    async def test_limit_does_not_report_success(self):
        self.bot._chat_call.return_value = {"message": {"content": "Done", "tool_calls": [self.call]}}
        self.reg.execute_tool.return_value = SkillResult(status=Status.SUCCESS, message="step one")
        with patch.object(agent.settings, "MAX_TOOL_ITERATIONS", 1):
            self.assertIn("couldn't verify", await self.bot.process("run"))


class LocalBridge(unittest.IsolatedAsyncioTestCase):
    async def test_origin_filter(self):
        import websockets
        from bridge.server import BridgeServer
        from websockets.exceptions import InvalidHandshake
        server = BridgeServer(port=0)
        await server.start()
        self.addAsyncCleanup(server.stop)
        port = server._server.sockets[0].getsockname()[1]
        url = f"ws://127.0.0.1:{port}"
        for origin in ("http://localhost:1420", "http://tauri.localhost"):
            async with websockets.connect(url + ("?token=" + server.token if server.token else ""), origin=origin) as client:
                self.assertIn('"state"', await client.recv())
                await client.recv()
        for origin in (None, "https://example.invalid"):
            with self.assertRaises(InvalidHandshake):
                async with websockets.connect(url, origin=origin):
                    self.fail("Unexpected connection")
