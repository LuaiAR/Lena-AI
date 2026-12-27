import sys
import tempfile
import unittest
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.config import settings
from resources.monitor import Monitor, monitor
from resources.context import trim
from knowledge.store import KnowledgeStore
from memory.long_term import LongTermMemory


class ResourceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(settings, "DATA_DIR", self.root))
        self.enterContext(patch.object(settings, "MEMORY_DIR", self.root))
        self.enterContext(patch.object(settings, "ENABLE_RAG", False))

    def test_probe_cache_and_absence(self):
        m = Monitor()
        ram = self.enterContext(patch("resources.monitor.psutil.virtual_memory",
                                     return_value=SimpleNamespace(available=8*1024**3)))
        smi = self.enterContext(patch("resources.monitor.subprocess.run",
                                      return_value=SimpleNamespace(stdout="Mock, 2048, 8192\n")))
        with patch("resources.monitor.time.monotonic", side_effect=[0, 4, 6, 6]):
            self.assertEqual(m.sample(), (8192, ("Mock", 2048, 8192)))
            self.assertEqual(m.sample()[1][1], 2048)
            smi.assert_called_once()
            self.assertIn("creationflags", smi.call_args.kwargs)
            smi.side_effect = FileNotFoundError()
            self.assertEqual(m.sample(), (8192, None))
        self.assertEqual(ram.call_count, 2)

    def test_activity_and_pressure(self):
        m = Monitor()
        bridge = SimpleNamespace(current_state="idle")
        with patch.dict(sys.modules, {"bridge.server": SimpleNamespace(bridge=bridge)}), \
                patch.object(m, "sample", return_value=(4096, None)) as sample:
            self.assertTrue(m.can_run_background())
            for kind in ("turn", "vision"):
                with m.activity(kind):
                    self.assertFalse(m.can_run_background())
            for state in ("listening", "thinking", "speaking"):
                bridge.current_state = state
                self.assertFalse(m.can_run_background())
            bridge.current_state = "idle"
            with patch("resources.monitor.logger.warning") as log:
                sample.return_value = (1, None)
                self.assertFalse(m.can_run_background())
                sample.return_value = (8192, ("Mock", 1, 2048))
                self.assertFalse(m.can_run_background())
                log.assert_called_once()
            sample.return_value = (8192, None)
            self.assertTrue(m.can_run_background())

    def test_keywords_and_resume(self):
        model = Mock()
        model.return_value = np.ones((1, 2))
        store = KnowledgeStore(self.root, model)
        self.addCleanup(store.close)
        with patch.object(monitor, "sample", return_value=(1, None)) as sample:
            store.ingest("example", "v", "violet")
            self.assertEqual(store.search("violet")[0]["text"], "violet")
            model.assert_not_called()
            thread = store.worker
            sample.return_value = (8192, None)
            thread.join(4)
            self.assertFalse(thread.is_alive())
            self.assertIsNotNone(store.db.execute("select embedding from chunks").fetchone()[0])

    def test_context(self):
        messages = [{"role":"system","content":"system"}, {"role":"user","content":"old"*200},
                    {"role":"assistant","content":"old answer"}, {"role":"user","content":"keep"},
                    {"role":"tool","content":"x"*4000,"tool_call_id":"abc"}]
        with patch.object(settings, "LLM_CONTEXT_TOKENS", 240):
            output = trim(messages, [], 3)
        self.assertEqual(output[:2], [messages[0], messages[3]])
        self.assertIn("[truncated]", output[-1]["content"])
        self.assertEqual(output[-1]["tool_call_id"], "abc")
        self.assertEqual(len(messages[-1]["content"]), 4000)

    def test_memory_cache(self):
        mem = LongTermMemory()
        mem.add("purple")
        mem.search("purple")[0]["content"] = "mutated"
        self.assertEqual(mem.search("purple")[0]["content"], "purple")
        self.assertEqual(len(mem._cache), 1)
        mem.add("purple sunset")
        self.assertFalse(mem._cache)
        self.assertEqual(len(mem.search("purple")), 2)
        for i in range(40):
            mem.search("color" + str(i))
        self.assertEqual(len(mem._cache), 32)
        mem.clear()
        self.assertFalse(mem.search("purple"))
