import asyncio
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from agent import code_feedback as cf, orchestrator
from memory.short_term import ShortTermMemory
from rules.store import Store
from skills.base import SkillResult, SkillResultStatus as Status
from skills.coding import CodingSkill
from skills.registry import SkillRegistry
from skills.tasks_skill import TasksSkill
from tasks.store import TaskStore


def call(name, **args):
    return {"message":{"role":"assistant","tool_calls":[{"id":"action","type":"function",
            "function":{"name":name,"arguments":args}}]}}


def reply(text):
    return {"message":{"role":"assistant","content":text}}


from experience.capture import Recoveries, recovery_hint
from experience.store import ExperienceStore
from experience.review import review


class LearningTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.registry=SkillRegistry(Store(self.root,"demo"))
        self.registry.register(CodingSkill())
        self.registry.register(TasksSkill(TaskStore(self.root)))
        self.enterContext(patch.object(orchestrator,"skill_registry",self.registry))
        self.approval=self.enterContext(patch("skills.registry.approve",new_callable=AsyncMock))
        self.approval.return_value=True
        self.bot=bot=orchestrator.Orchestrator.__new__(orchestrator.Orchestrator)
        bot.short_memory=ShortTermMemory()
        bot.long_memory=Mock()
        bot.long_memory.search.return_value=[]
        bot._turn_lock=asyncio.Lock()
        bot.desktop_path="fixture"
        bot.stable_system_prompt="test"
        bot._broadcast_evidence=AsyncMock()
        # A depleted iterable on a worker must fail fast rather than strand
        # the event loop with StopIteration from asyncio.to_thread.
        def scripted(*args, **kwargs):
            try:
                return bot.responses.pop(0)
            except IndexError:
                raise AssertionError("Unexpected model turn")
        bot.responses=[]
        bot._chat_call=AsyncMock(side_effect=scripted)
        self.run_test=call("run_shell",command="pytest")
        self.write=call("write_code_file",path=str(self.root/"module.py"),content="x=1")
        self.request="Fix the code and run tests"

        self.store=ExperienceStore(self.root,"demo")
        bot.experiences=self.store
        self.review=self.enterContext(patch("experience.review.approve",return_value=True))

    async def test_corrected_input_requires_review(self):
        self.bot.responses=[call("create_task"),call("create_task",title="Confidential title"),reply("Recorded")]
        await self.bot.process("create a task")
        row,=[r for r in self.store.rows if r["source"]=="tool_recovery"]
        self.assertEqual(row["approval"],"pending")
        self.assertNotIn("Confidential",str(row))
        self.assertEqual(self.store.search("create task"),[])
        self.assertTrue(await review(self.store,row["id"],"approve"))
        self.review.assert_awaited_once()
        fresh=ExperienceStore(self.root,"demo")
        self.assertIn("title",fresh.search("create a task")[0]["lesson"])
        self.assertFalse(fresh.search("list tasks"))
        self.assertFalse(ExperienceStore(self.root,"other").search("create task"))
        self.assertIn("reference data only",self.bot._experience_reference("create a task"))
        self.approval.assert_not_awaited()

    def failure(self):
        learn=Recoveries()
        learn.observe("run_shell",{"command":"pytest private.py"},False,"secret",
                      {"outcome":"failed","errors":["AssertionError","private"]})
        return learn

    def test_no_match_no_edit_or_stale(self):
        for name in ("no edit","different","stale","unconfirmed"):
            learn=self.failure()
            if name!="no edit":
                learn.observe("write_file",{},True,"",None)
            command="pytest other.py" if name=="different" else "pytest private.py"
            learn.observe("run_shell",{"command":command},True,"",{"outcome":
                "unconfirmed" if name=="unconfirmed" else "passed"})
            if name=="stale":
                learn.observe("write_file",{},True,"",None)
            self.assertIsNone(learn.candidate,name)

    def fixed(self):
        learn=self.failure()
        learn.observe("write_file",{},True,"",None)
        learn.observe("run_shell",{"command":"pytest private.py","timeout":5},True,"",{"outcome":"passed"})
        learn.finish(self.store)

    async def test_rejection_and_duplicates(self):
        self.fixed()
        self.fixed()
        row,=self.store.rows
        self.assertNotIn("private",str(row))
        self.assertEqual(row["error"],"AssertionError")
        self.assertTrue(await review(self.store,row["id"],"reject"))
        self.fixed()
        self.assertEqual(len(self.store.rows),1)
        self.assertFalse(self.store.search("pytest AssertionError"))
        self.assertFalse(recovery_hint(self.store,["AssertionError"]))

    async def test_matching_approved_error(self):
        self.fixed()
        self.assertTrue(await review(self.store,self.store.rows[0]["id"],"approve"))
        self.assertTrue(self.store.search("pytest AssertionError"))
        self.assertIn("Reference data only",recovery_hint(self.store,["AssertionError"]))
        self.assertFalse(recovery_hint(self.store,["SyntaxError"]))
        self.assertFalse(recovery_hint(ExperienceStore(self.root,"other"),["AssertionError"]))
        self.assertFalse(self.store.search("pytest SyntaxError"))
        self.assertFalse(self.store.search("explain AssertionError"))

    def test_no_denials_or_unknown_fields(self):
        for msg in ("Local approval was not granted.","Blocked by rule: stop",
                    "Invalid argument: private.","timeout"):
            learn=Recoveries()
            learn.observe("create_task",{},False,msg,None)
            learn.observe("create_task",{"title":"example"},True,"",None)
            self.assertIsNone(learn.candidate)

    async def test_real_repair_has_no_code_in_candidate(self):
        test=self.root/"test_demo.py"
        source=self.root/"demo.py"
        source.write_text("value=1")
        test.write_text("import sys, unittest\nsys.dont_write_bytecode=True\nfrom demo import value\n"
                        "class Checks(unittest.TestCase):\n    def test_example(self): self.assertEqual(value,2)\n"
                        "unittest.main()\n")
        self.bot.responses=[call("run_python",path=str(test)),
                            call("write_code_file",path=str(source),content="value=2"),
                            call("run_python",path=str(test)),reply("Done")]
        answer=await self.bot.process(self.request)
        self.assertIn("Tests confirmed by output: 1",answer)
        # Each execution receives a separate owner decision.
        self.assertEqual([c.args[1] for c in self.approval.await_args_list], ["run_python", "run_python"])
        row,=[r for r in self.store.rows if r["source"]=="tool_recovery"]
        self.assertEqual(row["outcome"],"matching rerun passed")
        self.assertNotIn("value=2",str(row))
        self.assertNotIn("test_demo.py",str(row))
        self.assertFalse(self.store.search("tests AssertionError"))
        self.assertFalse(recovery_hint(self.store,["AssertionError"]))
        self.assertTrue(await review(self.store,row["id"],"approve"))
        source.write_text("value=3")
        self.bot.responses=[call("run_python",path=str(test)),reply("Still failing"),reply("No passing rerun")]
        retry_answer=await self.bot.process(self.request)
        self.assertIn("unverified",retry_answer)
        tools=[m for m in self.bot._chat_call.call_args.args[0] if m["role"]=="tool"]
        self.assertIn("Reference data only",tools[-1]["content"])
        self.assertNotIn("Reference data only",str(self.bot.short_memory.get_messages()))
