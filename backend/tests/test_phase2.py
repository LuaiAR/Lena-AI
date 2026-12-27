import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import numpy as np

from agent.orchestrator import Orchestrator
from core.config import settings
from memory.long_term import LongTermMemory
from memory.short_term import ShortTermMemory
from skills.memory_skill import MemorySkill


class MemoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for key, value in (("MEMORY_DIR", Path(tmp.name)), ("ENABLE_RAG", False)):
            override = patch.object(settings, key, value)
            override.start()
            self.addCleanup(override.stop)
        self.mem = LongTermMemory()

    def test_no_irrelevant_or_substring_hits(self):
        self.mem.add("The catalog is ready", importance=10)
        for q in ("", "what is my", "cat", "Where is my phone?"):
            self.assertEqual(self.mem.search(q), [])

    def test_duplicates_and_categories(self):
        self.assertTrue(self.mem.add("Studio Blue", "project"))
        self.assertFalse(self.mem.add(" STUDIO   blue ", "Project", 9))
        self.assertTrue(self.mem.add("Studio Blue", "general"))
        other = LongTermMemory()
        self.assertEqual(other.count(), 2)
        self.assertEqual(other.get_projects()[0]["importance"], 9)
        self.assertEqual(len(other.search("studio")), 1)

    def test_exact_id_and_semantic_results_coexist(self):
        self.mem.add("Project LY-87")
        self.mem.add("The lighting project")
        self.mem._rag_enabled = True
        self.mem._model = Mock()
        self.mem._model.embed.return_value = [[0, 1] + [0]*382]
        self.mem._embeddings = np.eye(2,384)
        hits = self.mem.search("LY-87")
        self.assertEqual([m["content"] for m in hits], ["Project LY-87", "The lighting project"])
        self.mem._model.embed.side_effect = RuntimeError()
        self.assertEqual(len(self.mem.search("LY-87")), 1)

    def test_bad_json_preserved(self):
        path = self.mem.memory_file
        path.write_text("{broken")
        other = LongTermMemory()
        with self.assertRaises(RuntimeError):
            other.add("new memory")
        self.assertEqual(path.read_text(), "{broken")

    def test_failed_replace_preserves_state(self):
        self.mem.add("Before")
        with patch("memory.long_term.os.replace", side_effect=OSError()):
            with self.assertRaises(OSError):
                self.mem.add("After")
        self.assertEqual(self.mem.count(), 1)
        self.assertEqual(LongTermMemory().count(), 1)

    def test_cache_invalidated_on_same_size_edit(self):
        self.mem.add("one")
        self.mem._embeddings = np.eye(1,384)
        self.mem._save_index()
        with patch.object(settings, "ENABLE_RAG", True), patch.object(LongTermMemory, "_init_embedder"):
            self.assertIsNotNone(LongTermMemory()._embeddings)
            path = self.mem.memory_file
            path.write_text(json.dumps([{"content": "two"}]))
            self.assertIsNone(LongTermMemory()._embeddings)

    def test_skill_duplicate_receipt(self):
        skill = MemorySkill(self.mem)
        for word in ("saved", "already"):
            result = asyncio.run(skill.execute("remember", {"content": "Meeting time"}))
            self.assertIn(word, result.message)

    def test_notes_only_in_current_request(self):
        bot = Orchestrator.__new__(Orchestrator)
        bot.long_memory = self.mem
        bot.short_memory = ShortTermMemory()
        bot.stable_system_prompt = "Lena"
        bot.desktop_path = "test"
        self.mem.add("studio PRIVATE " + "x" * 4000)
        bot.short_memory.add("user", "studio")
        with patch.object(settings, "ENABLE_LONG_TERM_MEMORY", True):
            messages, notes = asyncio.run(bot._build_messages("studio"))
        self.assertLessEqual(len(notes[0]["content"]), 600)
        self.assertNotIn("PRIVATE", messages[0]["content"])
        self.assertIn("PRIVATE", messages[-1]["content"])
        self.assertEqual(bot.short_memory.get_messages()[-1]["content"], "studio")

    def test_conversation_about_a_run_is_not_a_command(self):
        bot = Orchestrator.__new__(Orchestrator)
        bot._turn_lock = asyncio.Lock()
        bot.short_memory = ShortTermMemory()
        bot.long_memory = self.mem
        bot.stable_system_prompt = "Lena"
        bot.desktop_path = "test"
        bot._chat_call = AsyncMock(return_value={"message": {"content": "Nice!"}})
        with patch("agent.orchestrator.skill_registry") as reg:
            reg.get_all_tools.return_value = [{"type": "function"}]
            self.assertEqual(asyncio.run(bot.process("I went for a run")), "Nice!")
            bot._chat_call.assert_called_once()
