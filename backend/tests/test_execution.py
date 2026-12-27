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


from agent.execution import Execution, LIMIT, Checkpoint
from skills.protection import write_with_backup


def batch(*calls):
    return {"message": {"tool_calls": [
        {"function": {"name": name, "arguments": args}} for name, args in calls]}}

DONE = {"message": {"content": "All done"}}


class ExecutionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.reg = SkillRegistry(Store(root, "demo"))
        self.reg.register(FilesSkill())
        self.reg.register(TasksSkill(TaskStore(root)))
        self.enterContext(patch.object(orchestrator, "skill_registry", self.reg))
        self.approve = self.enterContext(patch("skills.registry.approve", new=AsyncMock(return_value=True)))
        self.bot = bot = orchestrator.Orchestrator.__new__(orchestrator.Orchestrator)
        bot.short_memory = ShortTermMemory()
        bot.long_memory = Mock()
        bot.long_memory.search.return_value = []
        bot._turn_lock = asyncio.Lock()
        bot.desktop_path = "test"
        bot.stable_system_prompt = "test"
        bot._broadcast_evidence = AsyncMock()
        bot._chat_call = AsyncMock()
        self.path = str(root / "sample.txt")
        self.write = ("write_file", dict(path=self.path, content="hello\nworld"))
        self.read = ("read_file", dict(path=self.path))
        self.request = f'Write "{self.path}" then read it back'

    async def run_turn(self, *responses):
        queue = list(responses)
        def scripted(*args, **kwargs):
            if not queue:
                raise AssertionError("Unexpected model turn")
            item = queue.pop(0)
            if isinstance(item, BaseException):
                raise item
            return item
        self.bot._chat_call.side_effect = scripted
        return await self.bot.process(self.request)

    async def test_resume_after_early_answer(self):
        reply = await self.run_turn(batch(self.write), DONE, batch(self.read), DONE)
        self.assertEqual(reply, "All done")
        self.assertEqual(Path(self.path).read_text(), "hello\nworld")
        self.assertEqual(self.bot._chat_call.call_count, 4)

    async def test_partial(self):
        reply = await self.run_turn(batch(self.write), DONE, DONE)
        self.assertIn("remain unverified", reply)
        self.assertNotIn("Confirmed in order", reply)

    async def test_approval(self):
        Path(self.path).write_text("original"*200)
        self.approve.return_value = False
        reply = await self.run_turn(batch(self.write, self.read))
        self.assertEqual(Path(self.path).read_text(), "original"*200)
        self.assertIn("Still unverified: write file", reply)
        self.approve.assert_awaited_once()

    async def test_duplicate(self):
        reply = await self.run_turn(batch(self.write, self.write), batch(self.read), DONE)
        self.assertIn("nothing repeated", str(self.bot._chat_call.call_args_list[1]))
        self.assertEqual(reply, "All done")
        self.approve.assert_not_awaited()

    async def test_early_close(self):
        reply = await self.run_turn(batch(self.write, ("complete_task", {"id":"invalid","result":"done"})), {"message":{"content":"Task left open"}})
        self.assertIn("Verify first", str(self.bot._chat_call.call_args))
        self.assertIn("Task left open", reply)

    async def test_cap(self):
        reply = await self.run_turn(batch(*([self.write]*(LIMIT+1))))
        self.assertIn("limit reached", reply)
        self.assertFalse(Path(self.path).exists())

    def test_wrong_read(self):
        run = Execution(self.request)
        run.success(*self.write)
        run.success("read_file", {"path":self.path+"x"})
        self.assertEqual(len(run.pending()), 1)
        self.assertNotIn(self.path, run.summary())

    def test_mismatch(self):
        with patch.object(Path, "write_text", lambda p,*a,**kw: p.write_bytes(b"x")):
            with self.assertRaisesRegex(OSError, "did not match"):
                write_with_backup(Path(self.path), "abc")

    def test_quoted_prose(self):
        self.assertFalse(Execution('Write "hello then move this"').steps)

    def test_conditional(self):
        self.assertFalse(Execution("Read a file then move it if empty").steps)

    async def test_model_disconnect(self):
        reply = await self.run_turn(batch(self.write), ConnectionError())
        self.assertIn("Model unavailable", reply)
        self.assertIn("Still unverified: read file", reply)

    async def partial_write(self):
        await self.run_turn(batch(self.write), DONE, DONE)
        self.assertIsNotNone(self.bot._checkpoint)

    async def test_continue_after_status(self):
        await self.partial_write()
        self.assertIn("Still unverified: read file", await self.bot.process("What's left?"))
        self.assertEqual(self.bot._chat_call.call_count, 3)
        self.bot._chat_call.side_effect = [batch(self.read), DONE]
        self.assertEqual(await self.bot.process("continue"), "All done")
        self.assertIsNone(self.bot._checkpoint)
        self.approve.assert_not_awaited()
        self.assertEqual(self.bot.short_memory.get_messages()[-2]["content"], "continue")

    async def test_wrong_resume_target(self):
        await self.partial_write()
        self.bot._chat_call.side_effect = [batch(("read_file", {"path":self.path+"x"}))]
        with patch.object(self.reg, "execute_tool") as dispatch:
            self.assertIn("did not match", await self.bot.process("resume"))
            dispatch.assert_not_called()

    async def test_cancel_partial(self):
        await self.partial_write()
        self.assertIn("cleared",await self.bot.process("cancel"))
        self.assertTrue(Path(self.path).exists())
        self.assertIsNone(self.bot._checkpoint)

    async def test_topic_change(self):
        await self.partial_write()
        self.bot._chat_call.side_effect = [DONE]
        await self.bot.process("tell me a joke")
        self.assertIsNone(self.bot._checkpoint)

    async def test_clear_checkpoint(self):
        await self.partial_write()
        self.bot.clear_short_memory()
        self.assertIsNone(self.bot._checkpoint)

    async def test_no_implicit_mutation(self):
        Path(self.path).write_text("before")
        self.request = f'Read "{self.path}" then write a report'
        await self.run_turn(batch(self.read), DONE, DONE)
        self.assertIn("specify", await self.bot.process("continue"))
        self.approve.assert_not_awaited()

    def restart(self):
        self.bot.short_memory = ShortTermMemory()
        self.bot._progress = Checkpoint(self.root)
        self.bot._checkpoint = self.bot._progress.load()

    async def test_restart_status_only(self):
        self.restart()
        await self.partial_write()
        raw = self.bot._progress.path.read_text()
        for value in ("sample.txt", "hello", "world", "read it back"):
            self.assertNotIn(value, raw)
        self.restart()
        with patch.object(self.reg, "execute_tool") as dispatch:
            for prompt in ("where were we?", "continue"):
                reply = await self.bot.process(prompt)
                self.assertIn("Confirmed in order: write file", reply)
                self.assertIn("Still unverified: read file", reply)
            dispatch.assert_not_called()
        self.assertEqual(self.bot._chat_call.call_count, 3)
        await self.bot.process("cancel")
        self.restart()
        self.assertIsNone(self.bot._checkpoint)

    async def test_completion_removes_saved_progress(self):
        self.restart()
        await self.partial_write()
        self.bot._chat_call.side_effect = [batch(self.read), DONE]
        await self.bot.process("continue")
        self.restart()
        self.assertIsNone(self.bot._checkpoint)

    async def test_explicit_clear(self):
        self.restart()
        await self.partial_write()
        self.bot.clear_short_memory()
        self.restart()
        self.assertIsNone(self.bot._checkpoint)

    async def test_invalid_progress_preserved(self):
        path = Checkpoint(self.root).path
        for bad in ("{", "x"*1025, '{"version":1,"steps":["read_file","run_shell"],"confirmed":1}'):
            path.write_text(bad)
            self.restart()
            self.assertIsNone(self.bot._checkpoint)
            self.bot._progress.save(None)
            self.assertEqual(path.read_text(), bad)

    async def test_external_change(self):
        self.restart()
        await self.partial_write()
        path = self.bot._progress.path
        path.write_text("changed")
        await self.bot.process("cancel")
        self.assertEqual(path.read_text(), "changed")

    async def test_failed_save_keeps_session(self):
        self.restart()
        with patch("rules.store.atomic", side_effect=OSError()):
            await self.partial_write()
        self.assertIn("Still unverified", await self.bot.process("what remains?"))

    async def test_lock_recovery(self):
        locked = SkillResult(status=Status.ERROR, message="Cannot read file: [WinError 32] busy")
        ok = SkillResult(status=Status.SUCCESS, message="read")
        self.reg.execute_tool = AsyncMock(side_effect=[locked, ok])
        self.request = f'Read "{self.path}"'
        reply = await self.run_turn(batch(self.read), DONE)
        self.assertEqual(reply, "All done")
        calls = self.reg.execute_tool.await_args_list
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], calls[1])
        receipts = self.bot._broadcast_evidence.await_args.args[1]
        self.assertEqual([item["status"] for item in receipts], ["error", "success"])

    async def test_lock_still_busy(self):
        self.reg.execute_tool = AsyncMock(return_value=SkillResult(
            status=Status.ERROR, message="[WinError 33] busy"))
        self.request = "read then save"
        await self.run_turn(batch(self.read, self.write), DONE)
        self.assertIn("lock conflict", str(self.bot._chat_call.call_args))
        self.assertEqual(self.reg.execute_tool.await_count, 2)
        self.assertTrue(all(c.args[0]=="read_file" for c in self.reg.execute_tool.await_args_list))

    async def test_no_write_retry(self):
        for msg, hint in [("[WinError 32] busy","lock conflict"), ("[Errno 13] denied","permissions"),
                          ("[Errno 28] full","free space"), ("File contents did not match after writing.","partially")]:
            self.reg.execute_tool = AsyncMock(return_value=SkillResult(status=Status.ERROR, message=msg))
            await self.run_turn(batch(self.write, self.read), DONE)
            self.assertIn(hint, str(self.bot._chat_call.call_args))
            self.reg.execute_tool.assert_awaited_once()

    async def test_target_repair_before_read(self):
        Path(self.path).write_text("expected")
        self.request = f'Please read "{self.path}"'
        with patch.object(self.reg, "execute_tool", wraps=self.reg.execute_tool) as execute:
            reply = await self.run_turn(batch(("read_file", {"path":self.path+"x"})), DONE)
            self.assertEqual(reply, "All done")
            execute.assert_awaited_once_with("read_file", {"path":self.path+"x"})
            self.assertIn("asked only to read", str(self.bot._chat_call.call_args))

    async def test_missing_target_stops(self):
        self.request = f'Read "{self.path}"'
        await self.run_turn(batch(self.read), DONE)
        self.assertIn("Path not found. Recover without asking", self.bot._chat_call.call_args.args[0][1]["content"])
        self.assertEqual(self.bot._chat_call.call_count, 2)

    async def test_wrong_type_stops(self):
        self.request = f'Read "{self.root}"'
        await self.run_turn(batch(("read_file", {"path":str(self.root)})), DONE)
        self.assertIn("regular file", str(self.bot._chat_call.call_args))

    async def test_lock_retry_denied(self):
        self.reg.execute_tool = AsyncMock(side_effect=[
            SkillResult(status=Status.ERROR, message="[WinError 32] busy"),
            SkillResult(status=Status.ERROR, message="Blocked by rule: test")])
        self.request = "read then save"
        reply = await self.run_turn(batch(self.read, self.write))
        self.assertIn("Blocked by rule", reply)
        self.assertEqual(self.reg.execute_tool.await_count, 2)

    async def test_learn_verified(self):
        from agent.local_brain import Procedures
        skill = Procedures(self.root,self.reg)
        self.reg.register(skill)
        await self.run_turn(batch(self.write,self.read), DONE)
        self.assertIn("Learned", await self.bot.process("Learn that as File review"))
        item, = skill.items()
        self.assertIn("tool:write_file then tool:read_file", item["steps"])
        self.assertNotIn(self.path,str(item))
        self.assertNotIn("hello",str(item))
        self.approve.assert_awaited_once()
        self.assertEqual(self.approve.await_args.args[1], "learn_skill")
        self.bot.model = "demo"
        self.reg.get_skill("files").enabled=False
        reply = await self.bot.process("Use File review")
        self.assertIn("unavailable",reply)
        self.assertEqual(self.bot._chat_call.call_count,2)

    async def test_no_learn_unfinished(self):
        with patch("skills.engine.track") as track:
            await self.partial_write()
            self.assertFalse(any("sequence" in c.kwargs for c in track.call_args_list))
        self.assertIn("need a completed",await self.bot.process("Learn that as Review"))

    async def test_learning_approval_denied(self):
        from skills.policy import Decision
        self.enterContext(patch("skills.registry.policy.decide", return_value=Decision("confirm","test")))
        from agent.local_brain import Procedures
        skill = Procedures(self.root,self.reg)
        self.reg.register(skill)
        await self.run_turn(batch(self.write,self.read), DONE)
        self.approve.return_value=False
        self.assertIn("cancel", (await self.bot.process("Learn that as Review")).lower())
        self.assertFalse(list(skill.items()))
