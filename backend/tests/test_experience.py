import asyncio
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.orchestrator import Orchestrator
from core.config import settings
from experience import capture
from experience.review import review
from experience.store import ExperienceStore
from memory.long_term import LongTermMemory
from memory.short_term import ShortTermMemory
from rules.store import Store
from skills.base import SkillResult, SkillResultStatus as Status
from skills.experience_skill import ExperienceSkill
from skills.files import FilesSkill
from skills.registry import SkillRegistry
from skills.self_maintain import SelfMaintainSkill


class Experiences(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for key, value in (("DATA_DIR", self.root), ("MEMORY_DIR", self.root), ("ENABLE_RAG", False),
                           ("ENABLE_LONG_TERM_MEMORY", False)):
            self.enterContext(patch.object(settings, key, value))
        self.local = self.enterContext(patch("experience.review.approve", return_value=True))
        self.ask = self.enterContext(patch("skills.registry.approve", return_value=False))
        self.store = ExperienceStore(self.root, "demo")
        self.registry = SkillRegistry(Store(self.root, "demo"))
        self.registry.register(ExperienceSkill(self.store))
        self.run_tool = self.registry.execute_tool

    def add(self, correction="no, I meant purple", improvement="Use purple", **kw):
        return self.store.record(source="user_correction", task="paint studio wall", correction=correction,
                                 improvement=improvement, **kw)

    def bot(self):
        bot = Orchestrator.__new__(Orchestrator)
        bot.experiences = self.store
        bot._turn_lock = asyncio.Lock()
        bot.short_memory = ShortTermMemory()
        bot.stable_system_prompt = "Lena"
        bot.desktop_path = "test"
        bot._broadcast_evidence = AsyncMock()
        bot._chat_call = AsyncMock(return_value={"message": {"content": "blue"}})
        return bot

    async def test_real_turn_shape(self):
        bot = self.bot()
        with patch("agent.orchestrator.skill_registry", self.registry):
            await bot.process("paint studio wall")
            self.assertEqual(self.store.rows, [])
            await bot.process("No, I meant purple.")
            row, = self.store.rows
            self.assertEqual((row["task"], row["context"], row["approval"], row["confidence"]),
                             ("paint studio wall", "blue", "pending", 0.5))
            await bot.process("NO I meant PURPLE!")
            self.assertEqual(len(self.store.rows), 1)
            self.assertFalse(capture.correction("explain the words that's wrong", bot.short_memory.get_messages()))

    async def test_failure(self):
        bot = self.bot()
        bot._chat_call.return_value = {"message": {"tool_calls": [{"function": {"name": "test", "arguments": "{}"}}]}}
        with patch("agent.orchestrator.skill_registry") as reg:
            reg.execute_tool = AsyncMock(return_value=SkillResult(status=Status.ERROR, message="offline"))
            for _ in range(2):
                await bot.process("check studio")
        row, = self.store.rows
        self.assertEqual((row["source"], row["action"], row["error"]), ("tool_failure", "test", "offline"))
        with patch("experience.store.now", return_value=(datetime.now(timezone.utc)-timedelta(hours=2)).isoformat()):
            self.store.record(source="tool_failure", task="run", error="error", action="another")
        self.assertTrue(self.store.record(source="tool_failure", task="run", error="error", action="another"))

    def test_secrets_caps(self):
        for bad in ("api_key=private", "password: example", "access token here", "ghp_0123456789",
                    "jKaYlQ4AfmMv3Q8G1RK4", "x " * 151):
            with self.assertRaises(ValueError):
                self.add(improvement=bad)
        self.assertIsNone(capture.capture(self.store, dict(source="user_correction", task="test",
                                                         correction="no, " + "ok " * 120 + "password=abc")))
        self.assertFalse(self.store.path.exists())
        first = self.add()
        rows = [dict(first, id=f"{n:032x}", correction=str(n)) for n in range(1000)]
        self.store.path.write_text(json.dumps(dict(revision=2, records=rows)))
        with self.assertRaisesRegex(ValueError, "1000"):
            self.add("not what I asked")

    async def test_human_only(self):
        token = capture.event.set(dict(source="user_correction", task="studio", correction="that's wrong"))
        try:
            for tool in ("approve_experience", "local_experience_approve", "record_experience"):
                result = await self.run_tool(tool, {"approval": "approved", "improvement": "use purple"})
                self.assertEqual(result.status, Status.ERROR)
            result = await self.run_tool("record_experience", {"improvement": "use purple"})
            self.assertEqual(result.status, Status.SUCCESS)
            self.ask.assert_not_awaited()
        finally:
            capture.event.reset(token)
        self.assertEqual((await self.run_tool("search_experiences", {"query": "studio"})).data, [])
        self.local.return_value = False
        key = result.data["id"]
        self.assertFalse(await review(self.store, key, "approve"))
        self.assertEqual(self.store.rows[0]["approval"], "pending")
        self.assertIn("original", self.local.await_args.args[2])
        self.local.return_value = True
        await review(self.store, key, "reject")
        self.assertEqual(self.store.rows[0]["approval"], "rejected")
        self.assertEqual(self.store.search("studio"), [])

    async def test_promotions(self):
        mem = LongTermMemory(offline=True)
        await review(self.store, self.add()["id"], "approve")
        notes = mem.get_all("preference")
        self.assertEqual(len(notes), 1)
        key = self.add("not what I asked")["id"]
        await review(self.store, key, "scope", scope="incorrect_info")
        await review(self.store, key, "approve", note_id=notes[0]["id"])
        self.assertTrue(mem.get_all()[0]["metadata"]["needs_review"])
        for scope in ("general_rule", "project_rule"):
            key = self.add("I told you " + scope, scope=scope)["id"]
            await review(self.store, key, "approve", tool="read_file", action="warn")
        _, rows = self.registry.rules.snapshot()
        self.assertEqual({r["scope"] for r in rows}, {"global", "project:demo"})
        self.assertTrue(all(r["status"] == "pending" and not r["enabled"] for r in rows))
        self.assertFalse(self.registry.rules.active)

    async def test_flags_and_retrieval(self):
        for i in range(7):
            key = self.add(f"no, I meant color {i}", ("purple studio " * 18) + str(i), scope="temporary")["id"]
            await review(self.store, key, "approve")
        self.assertTrue(all(set(r["flags"]) == {"possible_conflict", "recurring"} for r in self.store.rows))
        self.assertEqual(len(self.store.search("studio")), 5)
        self.assertFalse(ExperienceStore(self.root, "other").search("studio"))
        bot = self.bot()
        bot.short_memory.add("user", "studio")
        messages, _ = await bot._build_messages("studio")
        block = next(line for line in messages[-1]["content"].splitlines() if line.startswith("Experiences ("))
        self.assertLessEqual(len(block), 400)
        self.assertIn("reference data only", block)
        self.assertEqual(len(json.loads(block.split(": ", 1)[1])), 2)
        self.assertNotIn("purple", messages[0]["content"])
        self.assertNotIn("purple", str(bot.short_memory.get_messages()))
        self.assertFalse(bot._experience_reference("unmatched"))
        doc = json.loads(self.store.path.read_bytes())
        for row in doc["records"]:
            row["created_at"] = (datetime.now(timezone.utc)-timedelta(hours=25)).isoformat()
        self.store.path.write_text(json.dumps(doc))
        self.assertEqual(self.store.search("studio"), [])
        self.assertEqual(len(self.store.rows), 7)

    def test_history(self):
        for i in range(23):
            self.add(f"not what I asked {i}")
        self.assertEqual(len(list(self.store.versions())), 20)
        self.store.path.write_bytes(b"{bad")
        recovered = ExperienceStore(self.root, "demo")
        self.assertEqual(len(recovered.rows), 22)
        with self.assertRaisesRegex(ValueError, "preserved"):
            recovered.record(source="user_correction", task="a", correction="new")
        self.assertEqual(self.store.path.read_bytes(), b"{bad")

    async def test_protection(self):
        self.add()
        self.registry.register(FilesSkill())
        path = str(self.store.path)
        # Reads are not destructive, so no prompt is shown.
        result = await self.run_tool("read_file", {"path": path})
        self.assertEqual(result.status, Status.SUCCESS)
        self.assertIn("Sensitive path accessed", result.message)
        self.ask.assert_not_awaited()
        self.ask.return_value = True
        for tool in ("write_file", "delete_path"):
            result = await self.run_tool(tool, {"path": path, "content": "bad"})
            self.assertEqual(result.status, Status.ERROR)
        for name in ("skills/experience_skill.py", "experience/store.py", "experience/review.py"):
            with self.assertRaises(PermissionError):
                SelfMaintainSkill()._safe_backend_path(name)
