import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from voice.english import WakeGate, chunks
from voice.pipeline import VoicePipeline
from voice.recorder import AudioRecorder


class EnglishTests(unittest.IsolatedAsyncioTestCase):
    def test_prefix(self):
        self.assertEqual(WakeGate().accept("Read notes."), "Read notes.")
        gate = WakeGate(True)
        for phrase in ("They said Hey Lena", "Hey Lenard", "read notes", "Lena"):
            self.assertEqual(gate.accept(phrase), "")
        self.assertEqual(gate.accept("Hey, Lena! Read notes."), "Read notes.")
        self.assertEqual(gate.accept("repeat"), "")

    def test_window(self):
        clock = Mock(return_value=10)
        gate = WakeGate(True, clock)
        self.assertFalse(gate.accept("Hey Lena."))
        clock.return_value = 21
        self.assertEqual(gate.accept("hello", started=17), "hello")
        self.assertFalse(gate.accept("again"))
        gate.accept("Hey Lena!")
        clock.return_value = 30
        self.assertFalse(gate.accept("late"))
        gate.accept("Hey Lena")
        gate.reset()
        self.assertFalse(gate.accept("after mute"))

    def test_speech(self):
        text = VoicePipeline._clean_for_speech("Dr. Fox can\u2019t open [notes](https://example.com) at 3.5.")
        self.assertEqual(list(chunks(text)), ["Dr. Fox can't open notes at 3.5."])
        parts = list(chunks("hello " * 100))
        self.assertTrue(all(0 < len(part) <= 220 for part in parts))
        self.assertEqual(" ".join(parts), ("hello " * 100).strip())

    def test_mute_cancels_standby(self):
        with patch("voice.recorder.sd.InputStream") as device:
            self.assertEqual(AudioRecorder().record_until_silence(cancelled=Mock(side_effect=[False, True])).size, 0)
            device.return_value.__exit__.assert_called_once()

    async def test_no_dispatch_without_wake(self):
        pipe = VoicePipeline.__new__(VoicePipeline)
        pipe.gate = WakeGate(True)
        pipe._generation = 0
        pipe.mic_enabled = asyncio.Event()
        pipe.mic_enabled.set()
        pipe._speech_lock = asyncio.Lock()
        pipe._set_state = AsyncMock()
        pipe.recorder = Mock()
        pipe.recorder.record_until_silence.return_value = np.ones(2000)
        pipe.stt = Mock()
        pipe.stt.transcribe.side_effect = [("unrelated speech", "en"), ("Hey Lena, report.", "en")]
        pipe.orchestrator = AsyncMock()
        pipe.speak = AsyncMock()
        await pipe.conversation_turn()
        pipe.orchestrator.process_stream.assert_not_awaited()
        await pipe.conversation_turn()
        pipe.orchestrator.process_stream.assert_awaited_once()
        self.assertEqual(pipe.orchestrator.process_stream.await_args.args[0], "report.")
