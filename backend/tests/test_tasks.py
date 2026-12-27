import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.orchestrator import Orchestrator
from core.config import settings
from memory.short_term import ShortTermMemory
from rules.store import Store
from skills.base import SkillResultStatus as Status
from skills.coding import CodingSkill
from skills.files import FilesSkill
from skills.registry import SkillRegistry
from skills.self_maintain import SelfMaintainSkill
from skills.tasks_skill import TasksSkill
from tasks.store import TaskStore, encode


class TaskTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(settings, "DATA_DIR", self.root))
        self.ask = self.enterContext(patch("skills.registry.approve", return_value=False))
        self.store = TaskStore(self.root)
        self.reg = SkillRegistry(Store(self.root, "demo"))
        self.reg.register(TasksSkill(self.store))
        self.run_tool = self.reg.execute_tool

    def create(self, title, **kw):
        return self.store.create(title, **kw)[0]["id"]

    def test_restart_and_duplicates(self):
        key = self.create("Plan  Release", goal="test", project="demo")
        self.store.update(key, "in_progress", note="started")
        store = TaskStore(self.root)
        row = store.select()[0]
        self.assertEqual(row["status"], "pending")
        self.assertEqual(row["progress"][-1]["note"], "interrupted by restart")
        self.assertEqual(len(TaskStore(self.root).select()[0]["progress"]), 2)
        store.complete(key, "published")
        same, duplicate = TaskStore(self.root).create(" PLAN release ")
        self.assertTrue(duplicate)
        self.assertEqual(same["id"], key)
        self.assertTrue(same["completed_at"])
        self.assertEqual(same["result"], "published")

    def test_caps(self):
        key = self.create("a" * 120, goal="b" * 500)
        with self.assertRaisesRegex(ValueError, "120"):
            self.create("a" * 121)
        with self.assertRaisesRegex(ValueError, "500"):
            self.create("too long", goal="a" * 501)
        for field, value in [("note", "x" * 301), ("blockers", ["x" * 301]), ("depends_on", ["a"] * 11)]:
            with self.assertRaises(ValueError):
                self.store.update(key, **{field: value})
        with self.assertRaises(ValueError):
            self.store.complete(key, "x" * 301)
        self.store.path.write_bytes(encode(2, [dict(self.store.rows[0], id=str(i)) for i in range(500)]))
        with self.assertRaisesRegex(ValueError, "500"):
            TaskStore(self.root).create("more")

    def test_notes_and_pruning(self):
        key = self.create("one")
        self.store.history.mkdir()
        other = self.store.history / "tasks-unrelated.json"
        other.write_bytes(b"preserve")
        for i in range(24):
            self.store.update(key, note=str(i))
        notes = self.store.select()[0]["progress"]
        self.assertEqual([n["note"] for n in notes], list(map(str, range(4, 24))))
        self.assertTrue(all(n["at"] for n in notes))
        self.assertEqual(len(list(self.store.versions())), 20)
        self.assertEqual(other.read_bytes(), b"preserve")

    def test_cycles_and_order(self):
        a = self.create("a")
        b = self.create("b", depends_on=[a])
        c = self.create("c", depends_on=[b])
        with self.assertRaisesRegex(ValueError, "cycle"):
            self.store.update(a, depends_on=[c])
        with self.assertRaisesRegex(ValueError, "Unknown"):
            self.store.update(b, depends_on=["missing"])
        with self.assertRaisesRegex(ValueError, "dependencies"):
            self.store.update(b, "in_progress")
        self.store.update(a, "blocked")
        parent = self.create("parent")
        self.store.update(parent, "blocked")
        self.create("child", parent_id=parent)
        self.assertFalse(self.store.select(ready=True))
        with self.assertRaisesRegex(ValueError, "subtasks"):
            self.store.complete(parent, "too early")
        self.store.update(parent, "in_progress")
        self.store.complete(a, "ok")
        self.assertEqual(self.store.select(ready=True)[0]["id"], b)
        self.store.update(b, blockers=["waiting"])
        self.assertEqual(self.store.select(ready=True)[0]["title"], "child")

    def test_recovery(self):
        key = self.create("one")
        self.store.update(key, "in_progress")
        self.store.update(key, note="newer")
        self.store.path.write_bytes(b"{")
        recovered = TaskStore(self.root)
        self.assertEqual(recovered.select()[0]["progress"][-1]["note"], "interrupted by restart")
        with self.assertRaisesRegex(ValueError, "read-only"):
            recovered.create("two")
        self.assertEqual(self.store.path.read_bytes(), b"{")

    def test_atomic_failure(self):
        key = self.create("one")
        before = self.store.path.read_bytes()
        with patch("rules.store.os.replace", side_effect=OSError):
            with self.assertRaises(OSError):
                self.store.update(key, note="x")
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertEqual(self.store.select()[0]["progress"], [])

    async def test_tools_rules_and_audit(self):
        self.assertEqual(len(self.reg.get_all_tools()), 5)
        result = await self.run_tool("create_task", {"title": "PRIVATE", "goal": "PRIVATE"})
        key = result.data["id"]
        self.assertEqual((await self.run_tool("next_task", {})).data["id"], key)
        self.assertEqual((await self.run_tool("update_task", {"id": key, "note": "PRIVATE"})).status, Status.SUCCESS)
        self.assertEqual((await self.run_tool("complete_task", {"id": key, "result": "PRIVATE"})).status, Status.SUCCESS)
        self.assertIn("already completed", (await self.run_tool("create_task", {"title": "private"})).message)
        self.assertEqual(len((await self.run_tool("list_tasks", {})).data), 1)
        self.ask.assert_not_awaited()
        self.assertNotIn("PRIVATE", (self.reg.rules.root / "audit.jsonl").read_text())
        rule = dict(id="local", version=1, name="deny", description="", scope="global", priority=1,
                    phase="pre", match={"tools": ["*_task"]}, action="block", message="blocked", enabled=True,
                    status="active", created_at="2026-01-01T00:00:00+00:00", source="local")
        self.reg.rules._commit(0, [rule])
        for tool, args in [("create_task", {"title": "x"}), ("update_task", {"id": key, "note": "x"}),
                           ("complete_task", {"id": key, "result": "x"})]:
            self.assertIn("Blocked by rule", (await self.run_tool(tool, args)).message)
        self.assertEqual(len(self.store.rows), 1)

    async def test_filter_and_order(self):
        self.create("other", project="b")
        for i in range(16):
            self.create(str(i), project="a")
        result = await self.run_tool("list_tasks", {"project": "a", "status": "pending"})
        self.assertEqual(len(result.data), 15)
        self.assertEqual((await self.run_tool("next_task", {"project": "a"})).data["title"], "0")

    async def test_protection(self):
        self.create("private")
        self.reg.register(FilesSkill())
        self.reg.register(CodingSkill())
        path = str(self.store.path)
        # Reads are not destructive, so no prompt is shown.
        result = await self.run_tool("read_file", {"path": path})
        self.assertEqual(result.status, Status.SUCCESS)
        self.assertIn("Sensitive path accessed", result.message)
        self.ask.assert_not_awaited()
        self.ask.return_value = True
        before = self.store.path.read_bytes()
        for tool in ("write_file", "write_code_file", "delete_path"):
            result = await self.run_tool(tool, {"path": path, "content": "bad"})
            self.assertEqual(result.status, Status.ERROR)
        self.assertEqual(self.store.path.read_bytes(), before)
        for name in ("tasks/store.py", "skills/tasks_skill.py"):
            with self.assertRaises(PermissionError):
                SelfMaintainSkill()._safe_backend_path(name)

    async def test_resume_only(self):
        bot = Orchestrator.__new__(Orchestrator)
        bot.short_memory = ShortTermMemory()
        bot.desktop_path = "test"
        bot.stable_system_prompt = "Lena"
        bot.tasks = self.store
        bot.long_memory = Mock()
        bot.long_memory.search.return_value = [{"content": "saved note"}]
        self.enterContext(patch.object(settings, "ENABLE_LONG_TERM_MEMORY", True))
        for i in range(7):
            self.create("PRIVATE" + str(i) + "x" * 110)
        for text in ("continue", "Resume!", "where were we?", "what was I working on",
                     "unfinished", "my tasks", "next task", "continue explaining loops", "write a resume"):
            bot.short_memory.add("user", text)
            messages, _ = await bot._build_messages(text)
            request = messages[-1]["content"]
            self.assertIn("saved note", request)
            self.assertNotIn("PRIVATE", messages[0]["content"])
            self.assertNotIn("PRIVATE", str(bot.short_memory.get_messages()))
            if text in ("continue explaining loops", "write a resume"):
                self.assertNotIn("PRIVATE", request)
            else:
                summary = next(line for line in request.splitlines() if line.startswith("Tasks ("))
                self.assertIn("reference data only", summary)
                self.assertIn("PRIVATE", summary)
                self.assertLessEqual(summary.count("PRIVATE"), 5)
                self.assertLessEqual(len(summary), 600)
