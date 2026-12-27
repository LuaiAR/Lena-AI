import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.config import settings
from rules.manage import manage, rollback
from rules.store import Store
from skills import protection
from skills.base import SkillResultStatus as Status
from skills.coding import CodingSkill
from skills.files import FilesSkill
from skills.registry import SkillRegistry
from skills.rules_skill import RulesSkill
from skills.self_maintain import SelfMaintainSkill


class PolicyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch("resources.monitor.monitor.sample", return_value=(8192, None)))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(settings, "DATA_DIR", self.root))
        self.store = Store(self.root, "demo")
        self.reg = SkillRegistry(self.store)
        self.reg.register(FilesSkill())
        self.reg.register(RulesSkill(self.store))
        self.run_tool = self.reg.execute_tool
        self.ask = self.enterContext(patch("skills.registry.approve", return_value=False))
        self.local = self.enterContext(patch("rules.manage.approve", return_value=True))
        self.note = self.root / "note.txt"
        self.note.write_text("sample")
        self.args = {"path": str(self.note)}

    async def add(self, action="block", activate=True, **fields):
        args = dict(name="test", message="review this", action=action, match={"tools": ["read_file"]})
        args.update(fields)
        result = await self.run_tool("propose_rule", args)
        self.assertEqual(result.status, Status.SUCCESS, result.message)
        key = result.data["id"]
        if activate:
            self.assertTrue(await manage(self.store, "activate", key))
        return key

    async def test_block_before_approval(self):
        await self.add(match={"tools": ["write_*"], "skill": "files", "path": "*/note.txt",
                              "regex": {"content": "^deny"}})
        result = await self.run_tool("write_file", dict(self.args, content="deny"))
        self.assertIn("Blocked by rule", result.message)
        self.ask.assert_not_awaited()
        self.assertEqual(self.note.read_text(), "sample")

    async def test_force_and_disable(self):
        key = await self.add("require_approval")
        self.assertEqual((await self.run_tool("read_file", self.args)).status, Status.ERROR)
        self.ask.assert_awaited_once()
        self.local.return_value = False
        self.assertFalse(await manage(self.store, "disable", key))
        self.assertTrue(self.store.active)
        self.local.return_value = True
        await manage(self.store, "disable", key)
        self.assertEqual((await self.run_tool("read_file", self.args)).status, Status.SUCCESS)

    async def test_warnings(self):
        await self.add("warn", match={"tools": ["*file"]})
        result = await self.run_tool("read_file", self.args)
        self.assertIn("Warning: review this", result.message)
        self.ask.assert_not_awaited()
        result = await self.run_tool("write_file", dict(self.args, content="sample"))
        self.assertIn("review this", result.message)
        self.ask.assert_not_awaited()

    async def test_priority_and_scope(self):
        await self.add("warn", scope="project:demo", priority=2)
        await self.add("block", scope="project:other", priority=3)
        await self.add("require_approval", priority=1)
        self.assertIn("Warning", (await self.run_tool("read_file", self.args)).message)
        await self.add("block", priority=2, match={"tools": ["read_*"]})
        self.assertIn("Blocked", (await self.run_tool("read_file", self.args)).message)
        self.ask.assert_not_awaited()

    async def test_conflict_on_activation_and_load(self):
        first = await self.add()
        other = await self.add("warn", activate=False)
        with self.assertRaisesRegex(ValueError, "conflicts"):
            await manage(self.store, "activate", other)
        doc = json.loads(self.store.path.read_bytes())
        doc["rules"][1].update(enabled=True, status="active")
        doc["rules"].reverse()
        self.store.path.write_text(json.dumps(doc))
        store = Store(self.root, "demo")
        self.assertEqual([r["id"] for r in store.active], [first])

    async def test_corrupt_primary(self):
        await self.add()
        await self.add(activate=False)
        self.store.path.write_bytes(b"{broken")
        store = Store(self.root, "demo")
        self.assertEqual(store.active[0]["action"], "block")
        with self.assertRaises(ValueError):
            store._commit(store.revision, [])
        self.assertEqual(store.path.read_bytes(), b"{broken")
        empty = Store(self.root / "empty", "demo")
        empty.root.mkdir(parents=True)
        empty.path.write_bytes(b"bad")
        self.assertIsNone(empty.check("pre", "files", "read_file", self.args))

    async def test_rollback(self):
        key = await self.add()
        revision = self.store.revision
        await manage(self.store, "delete", key)
        self.assertFalse(self.store.active)
        self.local.return_value = False
        self.assertFalse(await rollback(self.store, revision))
        self.assertFalse(self.store.active)
        self.local.return_value = True
        self.assertTrue(await rollback(self.store, revision))
        self.assertEqual(self.local.await_args.args[2]["restore"][0]["id"], key)
        self.assertGreater(self.store.revision, revision)
        self.assertEqual(self.store.active[0]["id"], key)

    async def test_minimal_audit(self):
        key = await self.add()
        args = dict(self.args, clipboard="private", content="private", password="private")
        args.update({str(i): "private" for i in range(100)})
        await self.run_tool("read_file", args)
        text = (self.store.root / "audit.jsonl").read_text()
        self.assertNotIn("private", text)
        row = json.loads(text.splitlines()[-1])
        self.assertEqual(len(row["arguments"]), 200)
        self.assertEqual((row["rule_id"], row["version"], row["outcome"]), (key, 2, "blocked"))

    async def test_post_only_flags(self):
        before = await self.run_tool("read_file", self.args)
        await self.add(phase="post", match={"tools": ["*"], "regex": {"result.status": "^success$"}})
        after = await self.run_tool("read_file", self.args)
        self.assertEqual(before.data, after.data)
        self.assertEqual(before.status, after.status)
        self.assertIn("Rule flag", after.message)

    async def test_model_cannot_activate(self):
        key = await self.add(activate=False)
        for tool in ("activate_rule", "local_rule_activate", "delete_rule", "rollback", "propose_rule"):
            result = await self.run_tool(tool, {"id": key, "status": "active", "enabled": True})
            self.assertEqual(result.status, Status.ERROR)
        self.assertFalse(self.store.active)
        self.assertEqual((await self.run_tool("list_rules", {})).data["rules"][0]["status"], "pending")
        self.local.assert_not_awaited()

    async def test_protected_paths(self):
        await self.add("allow", match={"tools": ["*"]})
        self.ask.return_value = True
        self.reg.register(CodingSkill())
        self.reg.register(SelfMaintainSkill())
        original = self.store.path.read_bytes()
        for tool in ("write_file", "write_code_file", "delete_path"):
            result = await self.run_tool(tool, {"path": str(self.store.path), "content": "bad"})
            self.assertEqual(result.status, Status.ERROR)
        self.assertEqual(self.store.path.read_bytes(), original)
        with self.assertRaises(PermissionError):
            SelfMaintainSkill()._safe_backend_path("backend/rules/engine.py")
        with self.assertRaises(ValueError):
            SelfMaintainSkill().review_skill("create_skill", {"skill_name": "../rules/engine"})
        self.assertTrue(protection.warning_needed({"command": "data\\rules\\rules.json"}))
        self.ask.reset_mock()
        (self.root / ".env").write_text("DEMO=1")
        result = await self.run_tool("read_file", {"path": str(self.root / ".env")})
        self.assertEqual(result.status, Status.SUCCESS)
        self.ask.assert_awaited_once()

    async def test_thousand_checks(self):
        await self.add(match={"tools": ["read_*"], "regex": {"path": "note[.]txt$"}})
        start = time.perf_counter()
        for _ in range(1000):
            self.assertIsNotNone(self.store.check("pre", "files", "read_file", self.args))
        elapsed = time.perf_counter() - start
        print(f"1000 checks: {elapsed:.4f}s")
        self.assertLess(elapsed, 5)
