import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.config import settings
from rules.store import Store
from skills import self_maintain as sm, engine, protection
from skills.registry import SkillRegistry
from skills.base import SkillResultStatus as Status


class EngineTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(settings, "DATA_DIR", self.root))
        self.enterContext(patch.object(sm, "CUSTOM_SKILLS_DIR", self.root / "custom"))
        self.reg = SkillRegistry(Store(self.root, "demo"))
        self.reg.register(sm.SelfMaintainSkill())
        self.ask = self.enterContext(patch("skills.registry.approve", return_value=False))
        self.args = dict(skill_name="demo", code="""from skills.base import BaseSkill, SkillResult, SkillResultStatus
class Demo(BaseSkill):
    name = 'demo'
    def get_tools(self): return [{'function':{'name':'example'}}]
    async def execute(self, name, args):
        return SkillResult(status=SkillResultStatus.SUCCESS, message='one')
""", manifest=dict(name="demo", description="example", triggers=["garden"], required_tools=[],
                   inputs={}, permissions=[], steps=["Demo"], expected_outputs=["one"],
                   validation=[dict(tool="example", arguments={}, expect="success")],
                   failure_handling="Report failure"))
        self.run_tool = self.reg.execute_tool

    async def test_required_and_review(self):
        args = self.args.copy()
        args.pop("manifest")
        result = await self.run_tool("create_skill", args)
        self.assertIn("Manifest required", result.message)
        self.ask.assert_not_awaited()
        self.args["code"] += "\ndef unused():\n import subprocess\n eval('0')\n"
        await self.run_tool("create_skill", self.args)
        self.assertIn("subprocess", self.ask.await_args.kwargs["warning"])
        self.assertIn("eval", self.ask.await_args.kwargs["warning"])
        self.assertFalse((self.root / "custom/demo.py").exists())

    async def test_versions(self):
        self.ask.return_value = True
        self.assertEqual((await self.run_tool("create_skill", self.args)).status, Status.SUCCESS)
        self.args["code"] = self.args["code"].replace("one", "two")
        self.ask.return_value = False
        await self.run_tool("create_skill", self.args)
        self.assertEqual(engine.manifest("demo")["version"], 1)
        self.ask.return_value = True
        self.args["manifest"]["validation"][0]["expect"] = "error"
        self.assertEqual((await self.run_tool("create_skill", self.args)).status, Status.ERROR)
        self.assertEqual(engine.manifest("demo")["version"], 1)
        self.args["manifest"]["validation"][0]["expect"] = "success"
        await self.run_tool("create_skill", self.args)
        self.assertEqual((await self.run_tool("example", {})).message, "two")
        self.assertEqual((await self.run_tool("test_skill", {"skill_name":"demo"})).status, Status.SUCCESS)
        await self.run_tool("rollback_skill", {"skill_name":"demo","version":1})
        self.assertEqual((await self.run_tool("example", {})).message, "one")
        self.assertTrue((engine.root() / "versions/demo/v2.json").exists())
        self.assertEqual(engine.manifest("demo")["version"], 3)
        self.args["skill_name"] = self.args["manifest"]["name"] = "other"
        self.args["code"] = self.args["code"].replace("'demo'", "'other'")
        self.assertEqual((await self.run_tool("create_skill", self.args)).status, Status.ERROR)
        self.assertIn("overlap", self.ask.await_args.kwargs["warning"])

    def test_tracking(self):
        for i in range(5):
            engine.track(self.root, "demo", i < 2)
        self.assertTrue(json.loads((engine.root()/"outcomes.json").read_bytes())["demo"]["review"])
        for _ in range(3):
            engine.track(self.root, sequence=["first", "second"])
        proposal, = (engine.root()/"proposals").glob("*.json")
        self.assertEqual(json.loads(proposal.read_bytes())["status"], "pending")
        with self.assertRaises(PermissionError):
            protection.check_edit(proposal)
