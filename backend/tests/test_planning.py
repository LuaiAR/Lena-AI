import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent import planning, orchestrator
from memory.short_term import ShortTermMemory
from rules.store import Store
from skills.base import SkillResult, SkillResultStatus as Status
from skills.files import FilesSkill
from skills.registry import SkillRegistry
from skills.tasks_skill import TasksSkill
from tasks.store import TaskStore


class PlanningTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.tasks = TaskStore(root)
        self.reg = SkillRegistry(Store(root, "demo"))
        self.reg.register(FilesSkill())
        self.reg.register(TasksSkill(self.tasks))
        self.enterContext(patch.object(orchestrator, "skill_registry", self.reg))
        self.bot = bot = orchestrator.Orchestrator.__new__(orchestrator.Orchestrator)
        bot.short_memory = ShortTermMemory()
        bot.long_memory = Mock()
        bot.long_memory.search.return_value = []
        bot._turn_lock = asyncio.Lock()
        bot.desktop_path = "test"
        bot.stable_system_prompt = "test"
        bot._broadcast_evidence = AsyncMock()
        bot._chat_call = AsyncMock()
        self.call = {"message": {"tool_calls": [{"function": {"name": "read_file", "arguments": {"path": "demo.txt"}}}]}}

    def test_classifier_and_parent(self):
        self.assertFalse(planning.complex_request("read a file"))
        for text in ("project", "set up a folder", "search and then save", "read and summarize", "a"*301):
            self.assertTrue(planning.complex_request(text))
        parent = self.tasks.create("parent")[0]["id"]
        child = self.tasks.create("child", parent_id=parent)[0]["id"]
        for op in (lambda: self.tasks.complete(parent, "done"), lambda: self.tasks.update(parent, "done")):
            with self.assertRaisesRegex(ValueError, "subtasks"):
                op()
        self.tasks.update(child, "cancelled")
        self.tasks.complete(parent, "finished")

    async def test_routing_and_retry(self):
        all_tools = self.reg.get_all_tools()
        chosen = planning.route(self.reg, all_tools, "my tasks", False)
        self.assertIn("next_task", [t["function"]["name"] for t in chosen])
        self.bot._chat_call.return_value = {"message": {"content": "ok"}}
        await self.bot.process("read a file")
        # Selection is local and additive: one model call with useful schemas.
        self.assertEqual(self.bot._chat_call.call_count, 1)
        offered = self.bot._chat_call.call_args.args[1]
        self.assertIn("read_file", [t["function"]["name"] for t in offered])
        self.bot._chat_call.reset_mock()
        await self.bot.process("project planning")
        self.assertIn(planning.HINT, self.bot._chat_call.call_args.args[0][-1]["content"])
        self.assertNotIn(planning.HINT, str(self.bot.short_memory.get_messages()))

    async def test_failure_bound(self):
        self.bot._chat_call.return_value = self.call
        for text, count in [("error", 3), ("Blocked by rule: no", 1), ("Local approval was not granted.", 1)]:
            self.reg.execute_tool = AsyncMock(return_value=SkillResult(status=Status.ERROR, message=text))
            self.assertIn(text, await self.bot.process("read file"))
            self.assertEqual(self.reg.execute_tool.await_count, count)

    async def test_alternative(self):
        self.bot._chat_call.side_effect = [self.call, {"message": {"content": "alternative"}}]
        self.reg.execute_tool = AsyncMock(return_value=SkillResult(status=Status.ERROR, message="missing"))
        self.assertEqual(await self.bot.process("read file"), "alternative")
        self.assertIn("missing", self.bot._chat_call.call_args.args[0][-1]["content"])

    def test_recovery_budget(self):
        budget = planning.Recovery()
        self.assertFalse(budget.exhausted("read_file", {"a": 1, "b": 2}))
        self.assertFalse(budget.exhausted("read_file", {"b": 2, "a": 1}))
        self.assertFalse(budget.exhausted("read_file", {"a": 2}))
        self.assertTrue(budget.exhausted("read_file", {"a": 1, "b": 2}))

    async def test_recovery_after_lookup(self):
        ok = SkillResult(status=Status.SUCCESS, message="found")
        error = SkillResult(status=Status.ERROR, message="private error")
        self.reg.execute_tool = AsyncMock(side_effect=[ok, error, ok, error, error])
        def batch(*paths):
            return {"message": {"tool_calls": [
                {"function": {"name": "read_file", "arguments": {"path": path}}}
                for path in paths]}}
        self.bot._chat_call.side_effect = [batch("first", "bad", "skip"), batch("lookup"), batch("bad"), batch("bad")]
        response = await self.bot.process("read files then summarize")
        self.assertIn("Stopped at read_file", response)
        self.assertEqual([c.args[1]["path"] for c in self.reg.execute_tool.await_args_list],
                         ["first", "bad", "lookup", "bad", "bad"])
        hint = self.bot._chat_call.call_args_list[1].args[0][1]["content"]
        self.assertIn("successful call numbers [1]", hint)
        self.assertIn("skipped 1", hint)
        self.assertIn("Tool read_file failed: private error", hint)
        self.assertIn("already tried", self.bot._chat_call.call_args.args[0][1]["content"])
        self.assertNotIn("Recovery:", str(self.bot.short_memory.get_messages()))

    async def test_corrected_step(self):
        self.reg.execute_tool = AsyncMock(side_effect=[
            SkillResult(status=Status.ERROR, message="missing"),
            SkillResult(status=Status.SUCCESS, message="found")])
        corrected = {"message": {"tool_calls": [
            {"function": {"name": "read_file", "arguments": {"path": "fixed"}}}]}}
        self.bot._chat_call.side_effect = [self.call, corrected, {"message": {"content": "summary"}}]
        self.assertEqual(await self.bot.process("read then summarize"), "summary")
        self.assertEqual(self.reg.execute_tool.await_count, 2)
