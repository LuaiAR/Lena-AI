import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent import orchestrator
from core.text import validate_arguments
from skills.base import SkillResult, SkillResultStatus as Status
from memory.short_term import ShortTermMemory
from rules.store import Store
from skills.files import FilesSkill
from skills.registry import SkillRegistry
from skills.tasks_skill import TasksSkill
from tasks.store import TaskStore

SCHEMA = {
    "properties": {
        "title": {"type": "string"},
        "priority": {"type": "string", "enum": ["low", "normal", "high"]},
        "count": {"type": "integer", "minimum": 1, "maximum": 10},
    },
    "required": ["title"],
}


class ValidateArguments(unittest.TestCase):
    def test_clean_args_pass(self):
        self.assertEqual(validate_arguments(SCHEMA, {"title": "ship it", "priority": "low"}), [])

    def test_missing_required(self):
        self.assertEqual(validate_arguments(SCHEMA, {"priority": "high"}),
                         ["missing required field 'title'"])
        self.assertTrue(validate_arguments(SCHEMA, {"title": None}))

    def test_enum_violation(self):
        problems = validate_arguments(SCHEMA, {"title": "x", "priority": "urgent"})
        self.assertEqual(len(problems), 1)
        self.assertIn("'priority' must be one of: 'low', 'normal', 'high'", problems[0])

    def test_numeric_bounds(self):
        self.assertIn("'count' must be at least 1",
                      validate_arguments(SCHEMA, {"title": "x", "count": 0})[0])
        self.assertIn("'count' must be at most 10",
                      validate_arguments(SCHEMA, {"title": "x", "count": 11})[0])
        self.assertEqual(validate_arguments(SCHEMA, {"title": "x", "count": 5}), [])
        self.assertEqual(validate_arguments(SCHEMA, {"title": True}), [])

    def test_empty_schema_and_unknown_keys_are_silent(self):
        self.assertEqual(validate_arguments({}, {"anything": 1}), [])
        self.assertEqual(validate_arguments(SCHEMA, {"title": "x", "extra": 9}), [])


class ValidationSteering(unittest.IsolatedAsyncioTestCase):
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

    async def test_missing_required_never_dispatches(self):
        self.reg.execute_tool = AsyncMock()
        self.bot._chat_call.return_value = {"message": {"tool_calls": [
            {"function": {"name": "create_task", "arguments": {}}}]}}
        answer = await self.bot.process("Create a task")
        self.assertIn("Invalid tool request", answer)
        self.assertIn("missing required field", answer)
        self.reg.execute_tool.assert_not_awaited()

    async def test_steered_retry_then_success(self):
        async def execute(name, *args, **kwargs):
            return SkillResult(status=Status.SUCCESS, message="done")

        self.reg.execute_tool = AsyncMock(side_effect=execute)
        broken = {"message": {"tool_calls": [
            {"function": {"name": "create_task", "arguments": {}}}]}}
        fixed = {"message": {"tool_calls": [
            {"function": {"name": "create_task", "arguments": {"title": "first"}}}]}}
        self.bot._chat_call.side_effect = [broken, fixed,
                                           {"message": {"content": "Done"}}]
        answer = await self.bot.process("Create a task")
        self.assertIn("Done", answer)
        self.reg.execute_tool.assert_awaited_once()
        self.assertEqual(self.reg.execute_tool.await_args.args[0], "create_task")
        self.assertEqual(self.reg.execute_tool.await_args.args[1]["title"], "first")

    async def test_persistent_violation_stops_after_retries(self):
        self.reg.execute_tool = AsyncMock()
        self.bot._chat_call.return_value = {"message": {"tool_calls": [
            {"function": {"name": "create_task", "arguments": {}}}]}}
        answer = await self.bot.process("Create a task")
        self.assertIn("Invalid tool request", answer)
        self.reg.execute_tool.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
