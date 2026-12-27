import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from bridge.snapshots import Snapshots
from core.config import settings
from skills.registry import SkillRegistry
from rules.store import Store
from tasks.store import TaskStore
from datetime import date
from bridge.insights import Insights, generate
from skills.tasks_skill import TasksSkill


class InsightTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory(dir=settings.BASE_DIR))
        self.data = Path(self.tmp)
        self.enterContext(patch.object(settings, "DATA_DIR", self.data))
        self.bot = SimpleNamespace(tasks=TaskStore(self.data))
        self.registry = SkillRegistry(Store(self.data,"demo"))
        self.registry.register(TasksSkill(self.bot.tasks))
        self.core = Snapshots(self.bot,self.registry,self.data)
        self.ins = self.core.insights
        self.bot.tasks.create("Plan release")

    async def test_decisions(self):
        key=self.ins.panel()["rows"][0]["id"]
        await self.ins.decide(key,"approve")
        self.assertEqual(Insights(self.core).panel()["saved"][0]["status"],"Approved")
        await self.ins.decide(key,"dismiss")
        self.assertNotIn(key,str(Insights(self.core).panel()))
        self.assertEqual(len(self.core.tasks()),1)
        self.assertNotIn("task recap",self.ins.path.read_text())

    async def test_create_once(self):
        send=AsyncMock()
        key=self.ins.panel()["rows"][0]["id"]
        msg=dict(type="insight_decision",id=key,action="task",title="injected")
        await asyncio.gather(self.core.handle(msg,send),self.core.handle(msg,send))
        self.assertEqual(len(self.core.tasks()),2)
        task=next(t for t in self.core.tasks() if t["project"]=="Insights")
        self.assertEqual(task["status"],"pending")
        self.assertNotIn("injected",task["title"])
        self.assertEqual(self.ins.panel()["saved"][0]["status"],"Task created")

    async def test_block(self):
        key=self.ins.panel()["rows"][0]["id"]
        with patch.object(self.registry,"execute_tool",AsyncMock(return_value=SimpleNamespace(status="error"))) as run:
            await self.ins.decide("unknown","task")
            run.assert_not_called()
            await self.ins.decide(key,"task")
            run.assert_awaited_once()
        self.assertEqual(self.ins.panel()["rows"][0]["id"],key)

    def test_signals(self):
        tasks=[dict(id=i,project=p,title="Ocean animation",status="blocked",blockers=["Missing file"],created_at="2026-01-01",updated_at="2026-01-02") for i,p in enumerate(["A","B","B","B"])]
        tasks += [dict(status="done",created_at="2026-01-01",completed_at="2026-01-12T15:30:00+00:00")]*3
        messages=[dict(role="user",content="VRAM test personal text")]*2
        lessons=[dict(scope="design",improvement="Preview the draft")]*2
        result=generate(tasks,lessons,[dict(id="abc",title="Scene",detail="Review")],messages,date(2026,1,13))
        self.assertEqual({r["kind"] for r in result},{"Recurring blocker","Conversation","Workflow","Unfinished work","Discovery","Lessons","Summary","Habit","Connection"})
        self.assertNotIn("personal text",str(result))
        self.assertEqual(len([i for i in result if i["kind"]=="Summary"]),2)

    def test_quiet(self):
        self.assertFalse(generate([],[],[],[dict(role="assistant",content="VRAM")]*3,date.today()))
