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


from skills.system import SystemSkill
from skills.memory_skill import MemorySkill


class ToolSelection(unittest.IsolatedAsyncioTestCase):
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
        self.reg.register(SystemSkill())
        self.reg.register(MemorySkill(bot.long_memory))

    def test_first_choice(self):
        cases = {
            "Please read the file demo.txt": "read_file",
            "Show files in Downloads": "list_directory",
            "Create a new folder called Iris": "create_directory",
            "List my tasks": "list_tasks",
            "Add a new task called draw": "create_task",
            "What's my next task?": "next_task",
            "Check CPU usage": "get_system_info",
            "List running processes": "list_processes",
            "Show saved notes": "list_memories",
            "Recall my favorite theme": "recall",
            "Check the size of iris.txt": "get_file_info",
        }
        for request, expected in cases.items():
            tools = planning.route(self.reg, self.reg.get_all_tools(), request,
                                   planning.complex_request(request))
            self.assertEqual([t["function"]["name"] for t in tools], [expected], request)

    def test_multistep_and_missing_skill(self):
        for request in ("Read the file and then create a task", "Search the web for blue"):
            tools = planning.route(self.reg, self.reg.get_all_tools(), request,
                                   planning.complex_request(request))
            self.assertGreater(len(tools), 1)
        self.assertFalse(planning.clarification("I made the file. What next?"))

    async def test_missing_target_question_is_preserved(self):
        q = "Which folder should I delete?"
        self.reg.execute_tool = AsyncMock()
        self.bot._chat_call.return_value = {"message":{"content":q}}
        self.assertEqual(await self.bot.process("Delete the folder"), q)
        self.bot._chat_call.assert_called_once()
        self.reg.execute_tool.assert_not_awaited()

    async def test_malformed_batch_cannot_partially_execute(self):
        self.reg.execute_tool = AsyncMock()
        valid = {"function":{"name":"create_task","arguments":{"title":"first"}}}
        for bad in (None, 42, {"function":None}, {"function":{"name":"read_file","arguments":"["}}):
            self.bot._chat_call.return_value = {"message":{"tool_calls":[valid,bad]}}
            self.assertIn("Invalid tool request", await self.bot.process("Create a task"))
        self.bot._chat_call.return_value = {"message":{"content":
            '<tool_call>{"name":"create_task","arguments":{"title":"first"}}</tool_call>'
            '<tool_call>broken</tool_call>'}}
        self.assertIn("Invalid tool request", await self.bot.process("Create a task"))
        self.reg.execute_tool.assert_not_awaited()

    async def test_unknown_tool_does_not_run_earlier_step(self):
        self.reg.execute_tool = AsyncMock()
        self.bot._chat_call.return_value = {"message":{"tool_calls":[
            {"function":{"name":"create_task","arguments":{"title":"first"}}},
            {"function":{"name":"nonexistent","arguments":{}}}]}}
        self.assertIn("Unavailable tool", await self.bot.process("Create a task"))
        self.reg.execute_tool.assert_not_awaited()

    async def test_bad_inputs_no_prompt_or_dispatch(self):
        ask = self.enterContext(patch("skills.registry.approve", new_callable=AsyncMock))
        for name, args in [
            ("move_path", {"source":"private.txt"}),
            ("write_file", {"path":"private.txt","content":5}),
            ("list_processes", {"sort_by":"private.txt"}),
            ("update_task", {"id":"x","depends_on":[1]}),
        ]:
            with patch.object(self.reg.get_skill_for_tool(name), "execute", new_callable=AsyncMock) as run:
                result = await self.reg.execute_tool(name,args)
                self.assertEqual(result.status,Status.ERROR,name)
                self.assertNotIn("private.txt", result.message)
                run.assert_not_awaited()
        ask.assert_not_awaited()

    async def test_harmless_command_runs_without_prompt(self):
        args = {"command":"echo example"}
        skill = self.reg.get_skill_for_tool("run_command")
        with patch("skills.registry.approve", return_value=True) as ask, \
                patch.object(skill, "execute", return_value=SkillResult(status=Status.SUCCESS,message="ok")) as run:
            await self.reg.execute_tool("run_command",args)
            ask.assert_not_awaited()
            run.assert_awaited_once_with("run_command",args)

    async def test_destructive_command_requires_approval(self):
        args = {"command":"del /s example.txt"}
        skill = self.reg.get_skill_for_tool("run_command")
        with patch("skills.registry.approve", return_value=True) as ask, \
                patch.object(skill, "execute", return_value=SkillResult(status=Status.SUCCESS,message="ok")) as run:
            await self.reg.execute_tool("run_command",args)
            ask.assert_awaited_once()
            run.assert_awaited_once_with("run_command",args)
