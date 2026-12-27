import asyncio
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent import orchestrator, verification as v
from memory.short_term import ShortTermMemory


class VerificationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.q = "A 120 dollar coat gets 25% off. Final price? Number only."
        self.client = Mock()
        self.create = self.client.with_options.return_value.chat.completions.create
        self.choice = Mock(finish_reason="stop")
        self.choice.message.tool_calls = []
        self.choice.message.content = json.dumps({"expression":"120*(1-25/100)"})
        self.create.return_value.choices = [self.choice]

    def test_exact(self):
        for question, answer in [("what is (6+4)*5?", "50"), ("0.1+0.2","0.3"),
                                 ("compute -3/8","-0.375"), ("90/3-4*5","10")]:
            self.assertEqual(v.calculate(question), answer)

    def test_word_calculations(self):
        for q,answer in [
            ("How many seconds are in 2.5 hours?", "9000 seconds"),
            ("How many kilometers in 1000 meters?", "1 kilometer"),
            ("How many minutes are in 3 hours?", "180 minutes"),
            ("What is the average of 12, 18 and 24?", "18"),
            ("Mean of 1, 2, and 3", "2"),
            ("Product of -2 and 3", "-6"),
            ("What is 15 percent of 250?", "37.5"),
            ("500 increased by 12%", "560"),
            ("80 decreased by 25%", "60"),
        ]:
            self.assertEqual(v.calculate(q),answer)
        for q in ("How many hours in 4 meters?", "What is 50% of 100 plus shipping?",
                  "mean of 2,3,5", "product of 1 and unknown", "How many seconds in 3 months?"):
            self.assertIsNone(v.calculate(q))

    def test_reject(self):
        for expr in ("1/0","1/3","8**200","9//3","__import__('os')","4+len([])",
                     "9"*25+"+1","2026-12-14","("*30+"1+1"+")"*30,"3+2; print(1)"):
            self.assertIsNone(v.calculate(expr))

    def test_routing(self):
        for question in ("hello","Please run 3 commands and give total?", "What is my price for 3?",
                         "Remember the total 56?", "Use the previous rate of 5%?"):
            self.assertIsNone(v.topic(question))
        self.assertEqual(v.topic(self.q),"quantity")
        self.assertEqual(v.topic("What is the Python output of x=3?"),"code")
        self.assertEqual(v.topic("Which order meets 3 deadlines?"),"constraints")
        self.assertFalse(v.eligible("Explain how much 2 plus 3 costs?"))

    def test_independent_no_tools(self):
        self.assertEqual(v.review(self.client,"demo",self.q,"100","quantity"),"90")
        kw=self.create.call_args.kwargs
        self.assertNotIn("tools",kw)
        self.assertEqual(kw["messages"][-1]["content"],self.q)
        self.assertNotIn("candidate",str(kw))
        self.assertEqual(self.client.with_options.call_args.kwargs["max_retries"],0)

    def test_preserve_units_and_skip_context(self):
        q="How much does a 120 dollar coat cost after a 25% discount?"
        self.assertEqual(v.review(self.client,"demo",q,"$90.00","quantity"),"$90.00")
        self.assertFalse(v.eligible("What is the current price for 2 tickets on 3 flights?"))
        self.assertFalse(v.eligible("How many users on server 4?"))
        self.assertEqual(v.review(self.client,"demo",q,"answer","constraints"),"answer")
        self.create.assert_called_once()

    def test_fallback(self):
        for raw in ["invalid", "{}", '{"expression":"120-25"}', '{"expression":"90+0"}',
                    '{"expression":"120-25/100+99"}','{"expression":"run()"}', '{"answer":"done"}']:
            self.assertIsNone(v.checked_value(self.q,raw))
        self.choice.message.tool_calls=[{"function":{"name":"test"}}]
        self.assertEqual(v.review(self.client,"demo",self.q,"original","quantity"),"original")
        self.choice.message.tool_calls=[]
        self.choice.finish_reason="length"
        self.assertEqual(v.review(self.client,"demo",self.q,"original","quantity"),"original")
        self.create.side_effect=TimeoutError()
        self.assertEqual(v.review(self.client,"demo",self.q,"original","quantity"),"original")

    async def test_turn(self):
        bot=orchestrator.Orchestrator.__new__(orchestrator.Orchestrator)
        bot.short_memory=ShortTermMemory()
        bot._turn_lock=asyncio.Lock()
        bot._broadcast_evidence=AsyncMock()
        bot.model="demo"
        bot.client=self.client
        bot._chat_call=AsyncMock(return_value={"message":{"content":"draft"}})
        bot._build_messages=AsyncMock(side_effect=lambda q, turn:([{"role":"system","content":"sys"},
                                                         {"role":"user","content":q}],[]))
        with patch.object(orchestrator,"skill_registry") as reg:
            reg.get_all_tools.return_value=[]
            # Deterministic arithmetic is supplied as a reference, not a canned reply.
            self.assertEqual(await bot.process("2+3*4"),"draft")
            self.assertIn("14", bot._chat_call.call_args.args[0][-1]["content"])
            self.assertEqual(await bot.process("hello"),"draft")
            self.create.assert_not_called()
            self.assertEqual(await bot.process(self.q),"draft")
            self.assertEqual(bot.short_memory.get_messages()[-1]["content"],"draft")
            self.assertNotIn("expression",str(bot.short_memory.get_messages()))
            self.create.assert_not_called()
            reg.execute_tool.assert_not_called()
