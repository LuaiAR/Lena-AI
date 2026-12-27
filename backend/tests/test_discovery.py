import asyncio
import json
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.orchestrator import Orchestrator
from bridge.graph import build, clean, pages, private_fragments, protect_result, safe_reply
from bridge.snapshots import Snapshots, documents
from core.config import settings
from experience.store import ExperienceStore
from knowledge import watch
from knowledge.store import KnowledgeStore
from memory.long_term import LongTermMemory
from resources.monitor import monitor
from rules.store import Store
from skills.knowledge_skill import KnowledgeSkill
from skills.protection import check_edit
from skills.registry import SkillRegistry
from tasks.store import TaskStore


import os
from knowledge import discovery


class DiscoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=settings.BASE_DIR))).resolve()
        self.docs = self.root / "documents"
        self.docs.mkdir()
        self.data = self.root / "data"
        self.data.mkdir()
        self.enterContext(patch.object(settings, "DATA_DIR", self.data))
        self.enterContext(patch.object(settings, "MEMORY_DIR", self.data))
        self.ready = self.enterContext(patch.object(monitor, "can_run_background", return_value=True))
        self.enterContext(patch.object(monitor, "sample", return_value=(4096,None)))
        self.enterContext(patch("knowledge.watch.pick", return_value=str(self.docs)))
        self.ask = self.enterContext(patch("knowledge.watch.approve", return_value=True))
        self.registry = SkillRegistry(Store(self.data,"demo"))
        self.skill = KnowledgeSkill()
        self.registry.register(self.skill)
        self.addCleanup(lambda: self.skill.store and self.skill.store.close())
        self.bot = SimpleNamespace(tasks=TaskStore(self.data),long_memory=LongTermMemory(offline=True),
                                   experiences=ExperienceStore(self.data,"demo"),
                                   get_brain_snapshot=Mock(return_value={"files":[],"file_links":[]}))
        self.core = Snapshots(self.bot,self.registry)
        self.w = self.core.watch

        self.idle=self.enterContext(patch("knowledge.discovery.idle",return_value=True))

    async def enable(self):
        await self.w.change("add")
        self.key=watch.rows(self.w.config)[0]["id"]
        await self.w.change("enable",self.key)

    def scene(self,name="Ocean.blend"):
        p=self.docs/name
        p.write_bytes(b"not a real Blender scene")
        os.utime(p,(1000000000,1000000000))
        return p

    async def test_off_denied_busy(self):
        self.scene()
        await self.w.change("add")
        with patch("knowledge.discovery.scan") as scan:
            self.assertTrue(self.w.discover())
            key=watch.rows(self.w.config)[0]["id"]
            self.ask.return_value=False
            self.assertEqual(await self.w.change("enable",key),"Cancelled")
            self.w.discover()
            self.ask.return_value=True
            await self.w.change("enable",key)
            self.idle.return_value=False
            self.assertFalse(self.w.discover())
            scan.assert_not_called()
        self.assertFalse(self.w.ideas.exists())

    async def test_bridge_approval_dismiss_and_restart(self):
        scene=self.scene()
        send=AsyncMock()
        await self.w.change("add")
        folder=self.core.panel("folders")["rows"][0]
        self.assertFalse(folder["discovery"])
        await self.core.handle({"type":"enable_discovery","id":folder["id"]},send)
        self.assertTrue(send.await_args.args[0]["payload"]["rows"][0]["discovery"])
        self.assertTrue(self.w.wake.is_set())
        with patch.object(Path,"open",autospec=True,side_effect=self.guard_open(scene)):
            self.assertTrue(self.w.discover())
        card,=self.core.panel("folders")["ideas"]
        self.assertIn("Ocean.blend",card["detail"])
        await self.core.handle({"type":"dismiss_discovery","id":card["id"]},send)
        other=watch.Watch(self.registry,self.data)
        other.discover()
        self.assertFalse(other.discovery_panel()[0])
        self.assertEqual(scene.read_bytes(),b"not a real Blender scene")

    @staticmethod
    def guard_open(scene):
        original=Path.open
        def guard(p,*a,**kw):
            if p==scene:
                raise AssertionError("Opened scene")
            return original(p,*a,**kw)
        return guard

    async def test_marker_no_raw_text_and_stale(self):
        await self.enable()
        p=self.docs/"notes.md"
        p.write_text("- [ ] finish SILVERWAVE footage")
        await self.w.sync()
        self.w.discover()
        card,=self.core.panel("folders")["ideas"]
        self.assertIn("notes.md",card["detail"])
        self.assertNotIn("SILVERWAVE",self.w.ideas.read_text())
        p.write_text("Finished")
        self.w.discover()
        self.assertFalse(self.w.discovery_panel()[0])

    async def test_match_and_disable(self):
        await self.enable()
        (self.docs/"Ocean.blend").write_bytes(b"x")
        sub=self.docs/"scripts"
        sub.mkdir()
        (sub/"Ocean.py").write_text("raise AssertionError()")
        self.w.discover()
        card,=self.w.discovery_panel()[0]
        self.assertIn("Ocean.py",card["detail"])
        await self.w.change("disable",self.key)
        self.assertFalse(self.w.discovery_panel()[0])
        self.assertNotIn("Ocean.py",self.w.ideas.read_text())
        self.assertEqual(len(watch.rows(self.w.config)),1)

    async def test_ignored_and_blocked(self):
        await self.enable()
        self.scene("secret.blend")
        self.scene("medical.blend")
        self.scene(".hidden.blend")
        (self.docs/"node_modules").mkdir()
        self.scene("node_modules/hidden.blend")
        self.scene("Blocked.blend")
        with patch.object(self.registry.rules,"check",side_effect=lambda *args:
                          {"action":"require_approval"} if "Blocked" in args[-1]["path"] else None):
            self.w.discover()
        self.assertFalse(self.w.discovery_panel()[0])

    async def test_budget_and_removal(self):
        await self.enable()
        for i in range(5):
            self.scene(f"Scene{i}.blend")
        self.w.discover()
        self.w.discover()
        cards,_=self.w.discovery_panel()
        self.assertEqual(len(cards),2)
        await self.w.dismiss(cards[0]["id"])
        self.w.discover()
        self.assertEqual(len(self.w.discovery_panel()[0]),1)
        with patch("knowledge.discovery.date") as clock:
            clock.today.return_value.isoformat.return_value="2099-01-01"
            self.w.discover()
        self.assertEqual(len(self.w.discovery_panel()[0]),3)
        await self.w.change("remove",self.key)
        self.assertFalse(self.w.discovery_panel()[0])
        self.assertNotIn(".blend",self.w.ideas.read_text())

    async def test_busy_mid_scan_and_cap(self):
        await self.enable()
        for i in range(12):
            self.scene(f"Scene{i}.blend")
        self.idle.side_effect=[True,True,False]
        self.assertFalse(self.w.discover())
        self.assertFalse(self.w.ideas.exists())
        self.idle.side_effect=None
        with patch.object(discovery,"LIMIT",1):
            self.w.discover()
        self.assertIn("Partial",self.w.discovery_panel()[1])
        self.assertLessEqual(len(self.w.discovery_panel()[0]),1)

    async def test_corrupt_state_preserved(self):
        await self.enable()
        self.w.ideas.write_bytes(b"malformed")
        with self.assertRaises(ValueError):
            self.w.discover()
        self.assertEqual(self.w.ideas.read_bytes(),b"malformed")
