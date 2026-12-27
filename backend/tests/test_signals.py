import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch
from agent import orchestrator, local_brain
from bridge import signals
from bridge.snapshots import Snapshots
from core.config import settings
from experience.store import ExperienceStore
from memory.short_term import ShortTermMemory
from rules.store import Store
from skills.registry import SkillRegistry
from skills.rules_skill import RulesSkill
from skills.tasks_skill import TasksSkill
from tasks.store import TaskStore


class SignalTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.data=Path(self.enterContext(tempfile.TemporaryDirectory(dir=settings.BASE_DIR)))
        self.enterContext(patch.object(settings,"DATA_DIR",self.data))
        self.reg=SkillRegistry(Store(self.data,"demo"))
        self.enterContext(patch.object(orchestrator,"skill_registry",self.reg))
        self.broadcast=self.enterContext(patch("bridge.server.bridge.broadcast",new_callable=AsyncMock))
        bot=self.bot=orchestrator.Orchestrator.__new__(orchestrator.Orchestrator)
        bot.short_memory=ShortTermMemory()
        bot.long_memory=Mock()
        bot.long_memory.search.return_value=[]
        bot.desktop_path="test"
        bot.stable_system_prompt="test"
        bot.model="mock"
        bot._chat_call=AsyncMock()
        bot._turn_lock=asyncio.Lock()
        bot.tasks=TaskStore(self.data)
        bot.experiences=ExperienceStore(self.data,"demo")
        self.reg.register(TasksSkill(bot.tasks))
        self.reg.register(RulesSkill(self.reg.rules))
        self.reg.register(local_brain.Procedures(self.data))
        self.core=Snapshots(bot,self.reg,self.data)

    def fail_twice(self):
        for i in range(2):
            self.reg.rules.audit("create_task",{"parent_id":"private"},None,"error")

    async def test_direct_and_restore(self):
        await self.bot.process("What time is it?")
        events = [call.args[0] for call in self.broadcast.await_args_list]
        evidence = next(event for event in events if "receipts" in event)
        self.assertEqual(evidence["receipts"][0]["tool"], "local_clock")
        self.assertEqual(events[-1]["type"], "trace")
        with patch("skills.registry.approve",return_value=True):
            await self.bot.process("Learn skill Reports: Summarize my project results each week")
        send=AsyncMock()
        await self.core.handle(dict(type="get_evidence"),send)
        self.assertEqual(send.await_args.args[0]["receipts"][0]["tool"],"learn_skill")
        self.assertNotIn("project results",str(send.await_args))
        self.bot._chat_call.return_value={"message":{"content":"Hello"}}
        await self.bot.process("Good morning")
        self.assertEqual(self.bot.latest_evidence["receipts"],[])

    async def test_no_repeated_failure(self):
        self.bot._chat_call.return_value={"message":{"tool_calls":[{"function":{
            "name":"create_task","arguments":{"parent_id":"bogus","title":"Example"}}}]}}
        reply=await self.bot.process("Create a task for my report")
        self.assertIn("three times",reply)
        self.assertIn("standalone", str(self.bot._chat_call.call_args))
        self.assertEqual(self.bot._chat_call.call_count,3)
        self.assertFalse(self.bot.tasks.rows)
        self.assertNotIn("bogus",str(self.bot.latest_evidence))
        self.assertEqual(self.bot.latest_evidence["receipts"][0]["status"],"error")
        tools=self.bot._chat_call.call_args.args[1]
        self.assertIn("parent_id",next(t for t in tools if t["function"]["name"]=="create_task")["function"]["parameters"]["properties"])

    async def test_task_normalization(self):
        result=await self.reg.execute_tool("create_task",dict(title="Planning",parent_id=" "))
        self.assertEqual(result.status,"success")
        self.assertIsNone(self.bot.tasks.rows[0]["parent_id"])
        self.assertEqual((await self.reg.execute_tool("create_task",dict(title="Link",parent_id="absent"))).status,"error")

    async def test_rule_proposal(self):
        self.fail_twice()
        rule=self.core.panel("rules")["suggestions"][0]
        send=AsyncMock()
        await self.core.handle(dict(type="rule_suggestion",choice="propose",id=rule["id"]),send)
        panel=self.core.panel("rules")
        self.assertEqual((panel["active"],panel["pending"],panel["suggestions"]),(0,1,[]))
        self.assertIn("rule",[r["kind"] for r in self.core.panel("overview")["rows"]])
        self.assertFalse(self.reg.rules.check("pre","tasks","create_task",{"parent_id":"x"}))
        await signals.choose(self.core,rule["id"],"propose")
        self.assertEqual(self.core.panel("rules")["pending"],1)

    async def test_correction_dismissal(self):
        self.bot.experiences.record(source="user_correction",task="planning",action="create_task",correction="Ask before that")
        row=self.core.panel("rules")["suggestions"][0]
        await signals.choose(self.core,row["id"],"dismiss")
        self.assertFalse(self.core.panel("rules")["suggestions"])

    async def test_failure_insight_resolves(self):
        self.fail_twice()
        rows=self.core.insights.panel()["rows"]
        self.assertEqual(rows[0]["kind"],"Repeated failure")
        self.reg.rules.audit("create_task",{},None,"success")
        self.assertFalse(self.core.insights.panel()["rows"])

    def test_topic(self):
        messages=[dict(role="user",content="landscaping "+word) for word in ("garden","tools","budget")]
        self.assertIn("landscaping",signals.observations(self.core,messages,[],[])[0]["detail"])
        self.assertFalse(signals.observations(self.core,[messages[0]]*5,[],[]))

    def test_redaction(self):
        result=signals.receipts([dict(tool="read_file",status=s,message="private transcript") for s in ("error","success")])
        self.assertEqual([r["attempt"] for r in result],[1,2])
        self.assertNotIn("private transcript",str(result))

    async def test_rule_activation_scope(self):
        from rules.manage import manage
        row=self.bot.experiences.record(source="tool_failure",task="planning",action="create_task",error="Unknown parent ID")
        from experience.review import review
        with patch("experience.review.approve",return_value=True):
            await review(self.bot.experiences,row["id"],"approve",scope="workflow")
        key=self.core.panel("rules")["suggestions"][0]["id"]
        await signals.choose(self.core,key,"propose")
        store=self.reg.rules
        rule=store.snapshot()[1][0]
        with patch("rules.manage.approve",return_value=True),patch("rules.manage.gate",return_value=None):
            self.assertTrue(await manage(store,"activate",rule["id"]))
        self.assertFalse(store.check("pre","tasks","create_task",dict(title="standalone")))
        self.assertEqual(store.check("pre","tasks","create_task",dict(parent_id="existing"))["action"],"require_approval")

    async def test_declined_learning_is_not_success(self):
        from skills.policy import Decision
        self.enterContext(patch("skills.registry.policy.decide", return_value=Decision("confirm","test")))
        with patch("skills.registry.approve",return_value=False):
            await self.bot.process("Learn skill Weekly: Summarize the open tasks")
        self.assertEqual(self.bot.latest_evidence["receipts"][0]["status"],"cancelled")
        self.assertFalse(list(self.reg.get_skill("procedures").items()))
