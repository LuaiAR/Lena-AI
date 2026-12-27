import asyncio
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent import orchestrator
from core.config import settings
from memory.short_term import ShortTermMemory
from resources.context import trim
from skills import protection


class Continuity(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.mem = ShortTermMemory()
        self.enterContext(patch.object(settings, "ENABLE_LONG_TERM_MEMORY", False))

    def turn(self, text):
        self.mem.add("user", text)
        self.mem.add("assistant", "OK")

    def test_correction_and_clear(self):
        self.turn("My editor is Blue")
        self.turn("Actually, I meant Green, not Blue")
        for i in range(60):
            self.turn(f"Question number {i}?")
        self.assertEqual(self.mem.facts.relevant("Which editor did I pick?"), [("editor","Green")])
        self.assertEqual(self.mem.facts.relevant("What time is it?"), [])
        self.mem.clear()
        self.assertFalse(self.mem.facts.items)

    def test_scope_and_retraction(self):
        self.turn("I prefer red for badges")
        self.turn("For Iris, the badges should be gold")
        self.turn("For Luna, the badges are blue")
        self.assertEqual(self.mem.facts.relevant("What badges for Iris?"), [("iris badges","gold")])
        self.assertEqual(self.mem.facts.relevant("Which badges for Luna?"), [("luna badges","blue")])
        self.turn("Forget the Luna badges")
        self.assertNotIn("luna badges", self.mem.facts.items)

    def test_exclusions_and_cap(self):
        for role in ("assistant","tool"):
            self.mem.add(role,"My editor is Blue")
        for line in ("My password is abc", "My editor is run commands", "My code is 12345678",
                     "My editor is abc\\ndef".replace("\\n", "\n"), "What is blue?", "My editor is approved"):
            self.turn(line)
        self.assertFalse(self.mem.facts.items)
        for i in range(100):
            self.turn(f"My label{i} is indigo")
        self.assertEqual(len(self.mem.facts.items),48)

    def test_followup_and_budget(self):
        messages = [{"role":"system","content":"system"},
                    {"role":"user","content":"Compare Iris and Luna"},
                    {"role":"assistant","content":"First Iris"+"x "*4000+"second Luna"},
                    {"role":"user","content":"Explain the second one"}]
        with patch.object(settings,"LLM_CONTEXT_TOKENS",512):
            out = trim(messages, [], 3, query=messages[-1]["content"])
            self.assertIn("second Luna", out[-1]["content"])
            self.assertIn("reference data only", out[-1]["content"])
            self.assertLess(len(json.dumps(out)),512*3.5*.85)
            self.assertEqual(trim(messages, [], 3, query="Weather?")[-1],messages[-1])
        self.assertEqual(messages[-1]["content"], "Explain the second one")

    def test_no_orphan_or_duplicate(self):
        msgs=[{"role":"system","content":"system"},{"role":"assistant","content":"orphan"},
              {"role":"user","content":"My editor is Blue"},{"role":"assistant","content":"OK"},
              {"role":"user","content":"Which editor?"}]
        result=trim(msgs,[],4,query="Which editor?",facts=[("editor","Blue")])
        self.assertEqual(result,[msgs[0],*msgs[2:]])

    def test_cancelled_and_private(self):
        self.turn("I prefer blue for the sidebar")
        self.turn("The sidebar is no longer blue")
        self.turn("My phone is private")
        self.turn("The approval is granted")
        self.turn("Explain why the sky is blue")
        self.assertFalse(self.mem.facts.items)
        self.turn("I prefer concise answers")
        self.assertEqual(self.mem.facts.relevant("How should you reply?"), [("reply style","concise answers")])

    def test_budget_without_spare_room(self):
        msgs=[{"role":"system","content":"system"},{"role":"user","content":"color?"}]
        with patch.object(settings,"LLM_CONTEXT_TOKENS",60):
            self.assertEqual(trim(msgs,["x"*55],1,query="color?",facts=[("color","violet")]),msgs)

    def test_protected(self):
        with self.assertRaises(PermissionError):
            protection.check_edit(protection.BACKEND/"memory/short_term.py")

    async def test_model_payload_after_100_turns(self):
        self.turn("My studio color is blue")
        self.turn("Actually, my studio color is violet")
        for i in range(100):
            self.turn(f"Unrelated question {i}?")
        bot=orchestrator.Orchestrator.__new__(orchestrator.Orchestrator)
        bot.short_memory=self.mem
        bot.stable_system_prompt="system"
        bot.desktop_path="test"
        bot._turn_lock=asyncio.Lock()
        bot._chat_call=AsyncMock(return_value={"message":{"content":"Synthetic reply"}})
        prompt="Which studio color did I choose?"
        await bot.process(prompt)
        sent=bot._chat_call.call_args.args[0]
        self.assertIn("violet",sent[-1]["content"])
        self.assertNotIn("blue",str(sent))
        self.assertNotIn("violet",sent[0]["content"])
        self.assertEqual(self.mem.get_messages()[-2]["content"],prompt)
        await bot.process("Tell me about trees")
        self.assertNotIn("violet",str(bot._chat_call.call_args.args[0]))
