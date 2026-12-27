import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.config import settings
from skills.base import SkillResult, SkillResultStatus as Status
from skills.files import FilesSkill
from skills.registry import SkillRegistry


class RegistryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.files = FilesSkill()
        from rules.store import Store
        isolated = Store(Path(self.enterContext(tempfile.TemporaryDirectory())), "test")
        self.registry = SkillRegistry(isolated)
        self.registry.register(self.files)
        self.ask = self.enterContext(patch("skills.registry.approve", return_value=False))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(settings, "DATA_DIR", self.root / "data"))

    async def test_rejections_before_approval(self):
        run = self.registry.execute_tool
        for tool, args in [("unknown", {}), ("write_file", []), ("write_file", {"path": " "})]:
            self.assertEqual((await run(tool, args)).status, Status.ERROR)
        self.files.enabled = False
        result = await run("write_file", {"path": str(self.root / "x"), "content": "x"})
        self.assertIn("disabled", result.message)
        self.ask.assert_not_awaited()

    async def test_path_and_approval_boundary(self):
        target = self.root / "nested" / "note.txt"
        args = {"path": str(self.root / "unused" / ".." / "nested" / target.name)}
        run = self.registry.execute_tool
        write = dict(args, content="one")
        # A new file is not destructive: write it without a prompt.
        self.assertEqual((await run("write_file", write)).status, Status.SUCCESS)
        self.assertEqual(target.read_text(), "one")
        self.ask.assert_not_awaited()
        # Ordinary backed-up writes are safe.
        write = dict(args, content="two")
        self.ask.assert_not_awaited()
        self.ask.return_value = True
        self.assertEqual((await run("write_file", write)).status, Status.SUCCESS)
        self.assertEqual(target.read_text(), "two")
        # Reads never prompt. Deletion always does.
        self.assertEqual((await run("read_file", args)).status, Status.SUCCESS)
        self.assertEqual(self.ask.await_count, 0)
        self.assertEqual((await run("delete_path", args)).status, Status.SUCCESS)
        self.assertFalse(target.exists())
        self.assertEqual(self.ask.await_count, 1)


from skills import self_maintain as maintenance, trust


class TrustTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(settings, "DATA_DIR", root))
        self.enterContext(patch.object(maintenance, "CUSTOM_SKILLS_DIR", root))
        from rules.store import Store
        isolated = Store(Path(self.enterContext(tempfile.TemporaryDirectory())), "test")
        self.registry = SkillRegistry(isolated)
        self.enterContext(patch.object(maintenance, "skill_registry", self.registry))
        self.enterContext(patch.dict(sys.modules))
        self.registry.register(maintenance.SelfMaintainSkill())
        self.ask = self.enterContext(patch("skills.registry.approve", return_value=False))
        self.path = root / "demo.py"
        self.code = "from skills.base import BaseSkill\nclass Demo(BaseSkill):\n name='demo'\n def get_tools(self): return []\n async def execute(self,*args): pass\n"

    async def test_existing(self):
        self.path.write_bytes(self.code.encode())
        with self.assertRaisesRegex(ValueError, "untrusted"):
            maintenance.load_custom_skill_file(self.path)
        run = self.registry.execute_tool
        await run("trust_custom_skill", {"skill_name": "demo"})
        self.assertFalse(trust.manifest().exists())
        self.ask.return_value = True
        self.assertEqual((await run("trust_custom_skill", {"skill_name": "demo"})).status, Status.SUCCESS)
        self.assertEqual(maintenance.load_custom_skill_file(self.path), "demo")
        self.path.write_text("raise AssertionError()")
        with self.assertRaisesRegex(ValueError, "modified"):
            maintenance.load_custom_skill_file(self.path)

    async def test_creation(self):
        args = {"skill_name": "demo", "code": self.code, "manifest": {
            "name": "demo", "description": "Demo", "triggers": ["demo"], "required_tools": [],
            "permissions": [], "inputs": {}, "steps": [], "expected_outputs": [],
            "validation": [], "failure_handling": "Report errors"}}
        run = self.registry.execute_tool
        await run("create_skill", args)
        self.assertFalse(self.path.exists())
        self.ask.return_value = True
        self.assertEqual((await run("create_skill", args)).status, Status.SUCCESS)
        self.assertEqual(trust.entries()["demo.py"], trust.digest(self.path.read_bytes()))


from skills import protection
from skills.coding import CodingSkill


class ProtectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_guards(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(protection, "BACKEND", root))
        self.enterContext(patch.object(maintenance, "BACKEND_DIR", root))
        self.enterContext(patch.object(settings, "DATA_DIR", root))
        skill = maintenance.SelfMaintainSkill()
        for name in protection.PROTECTED:
            with self.assertRaises(PermissionError):
                skill._safe_backend_path("backend\\" + name)
        for name in ("backend/skills\\../approval.py", "../backend_extra/x"):
            with self.assertRaises(ValueError):
                skill._safe_backend_path(name)
        self.assertEqual(skill._safe_backend_path("backend\\agent/a.py"), root / "agent/a.py")
        for tool in ("patch_own_file", "rollback_file"):
            result = await skill.execute(tool, {"relative_path": "backend/skills\\approval.py", "new_content": "x"})
            self.assertIn("Protected", result.message)
        with self.assertRaises(ValueError):
            skill.review_skill("create_skill", {"skill_name": "../approval", "code": ""})
        for path in (root / "skills/approval.py", trust.manifest()):
            for writer, tool in ((FilesSkill(), "write_file"), (CodingSkill(), "write_code_file")):
                result = await writer.execute(tool, {"path": str(path), "content": "x"})
                self.assertEqual(result.status, Status.ERROR)
                self.assertFalse(path.exists())

    def test_advisory(self):
        for text in ("SKILLS\\custom\\a.py", "approval.py", trust.manifest().name):
            self.assertTrue(protection.warning_needed({"command": text}))
        self.assertFalse(protection.warning_needed({"command": "echo hi"}))


class ResponsivenessTests(unittest.IsolatedAsyncioTestCase):
    async def test_slow_command_yields(self):
        import asyncio
        import threading
        from skills.system import SystemSkill

        loop = asyncio.get_running_loop()
        started = asyncio.Event()
        release = threading.Event()

        def slow(*args):
            loop.call_soon_threadsafe(started.set)
            return release.wait(2)

        skill = SystemSkill()
        with patch.object(skill, "_run_command", slow):
            task = asyncio.create_task(skill.execute("run_command", {"command": "mock"}))
            await asyncio.wait_for(started.wait(), 3)
            release.set()
            self.assertTrue(await task)


class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_backups_and_trash(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        data = root / "data"
        self.enterContext(patch.object(settings, "DATA_DIR", data))
        folder = root / "notes"
        folder.mkdir()
        p = folder / "note.txt"
        p.write_bytes(b"original")
        files = FilesSkill()
        for skill, tool in ((files, "write_file"), (CodingSkill(), "write_code_file")):
            result = await skill.execute(tool, {"path": str(p), "content": tool})
            self.assertEqual(result.status, Status.SUCCESS)
        self.assertCountEqual([f.read_bytes() for f in (data / "backups").glob("*.bak")],
                              [b"original", b"write_file"])
        args = {"path": str(folder)}
        self.assertEqual((await files.execute("delete_path", args)).status, Status.ERROR)
        result = await files.execute("delete_path", dict(args, recursive=True))
        self.assertIn("moved to trash", result.message)
        self.assertEqual((Path(result.data["trash_path"]) / p.name).read_bytes(), b"write_code_file")
        p = root / "file"
        p.write_bytes(b"kept")
        result = await files.execute("delete_path", {"path": str(p)})
        self.assertEqual(Path(result.data["trash_path"]).read_bytes(), b"kept")


class BoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_sensitive_reads(self):
        from rules.store import Store
        isolated = Store(Path(self.enterContext(tempfile.TemporaryDirectory())), "test")
        registry = SkillRegistry(isolated)
        files = FilesSkill()
        registry.register(files)
        ask = self.enterContext(patch("skills.registry.approve", return_value=False))
        execute = self.enterContext(patch.object(
            files, "execute", return_value=SkillResult(status=Status.SUCCESS, message="ok")))
        for name in [".env.local", ".ssh/config", "credentials.json", "data/memory/note",
                     "api_key.txt", "User Data/Default", "passwords.txt", "private.pem"]:
            for tool in ("read_file", "get_file_info", "list_directory"):
                ask.reset_mock()
                result = await registry.execute_tool(tool, {"path": name})
                if name in {"api_key.txt", "User Data/Default", "data/memory/note"}:
                    self.assertEqual(result.status, Status.SUCCESS)
                    ask.assert_not_awaited()
                else:
                    self.assertEqual(result.status, Status.ERROR)
                    ask.assert_awaited_once()
        self.assertEqual(execute.await_count, 9)

    def test_collisions_and_reload(self):
        class Extension(FilesSkill):
            name = "extension"

            def get_tools(self):
                return [{"function": {"name": key}} for key in self.keys]

        from rules.store import Store
        isolated = Store(Path(self.enterContext(tempfile.TemporaryDirectory())), "test")
        registry = SkillRegistry(isolated)
        original = FilesSkill()
        registry.register(original)
        other = Extension()
        other.keys = ["fresh", "read_file"]
        registry.register(other)
        self.assertIsNone(registry.get_skill_for_tool("fresh"))
        other.name = "files"
        other.keys = ["fresh"]
        registry.register(other)
        self.assertIs(registry.get_skill("files"), original)
        other.name = "extension"
        registry.register(other)
        replacement = Extension()
        replacement.keys = ["new"]
        registry.register(replacement)
        self.assertIsNone(registry.get_skill_for_tool("fresh"))
        self.assertIs(registry.get_skill_for_tool("new"), replacement)
