import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
import numpy as np
from voice.pipeline import VoicePipeline
from voice.recorder import resolve_device
from voice.english import WakeGate


class HeadsetTests(unittest.IsolatedAsyncioTestCase):
    def test_route(self):
        self.assertIsNone(resolve_device("input"))
        devices = [dict(name="FxSound",max_output_channels=2),
                   dict(name="Headphones (HyperX Cloud Jet)",max_output_channels=2),
                   dict(name="Microphone (HyperX Cloud Jet)",max_input_channels=1)]
        with patch("voice.recorder.settings", AUDIO_INPUT_DEVICE="HyPerX", AUDIO_OUTPUT_DEVICE="cloud"), patch("voice.recorder.sd.query_devices",return_value=devices):
            self.assertEqual(resolve_device("input"),2)
            self.assertEqual(resolve_device("output"),1)
            devices.clear()
            with self.assertRaises(RuntimeError):
                resolve_device("input")

    def setUp(self):
        p = self.p = VoicePipeline.__new__(VoicePipeline)
        p._speech_lock = asyncio.Lock()
        p.mic_enabled = asyncio.Event()
        p.mic_enabled.set()
        p.gate = WakeGate()
        p._generation = 0
        p._set_state = AsyncMock()
        p.voice_notice = AsyncMock()
        p.recorder = Mock()
        p.recorder.record_until_silence.return_value = np.ones(2000)
        p.stt = Mock()
        async def respond(prompt, io):
            io.on_text_delta("Hello there.")
            return "Hello there."
        p.orchestrator = SimpleNamespace(process_stream=AsyncMock(side_effect=respond))
        p.tts = Mock()
        p.tts.synthesize_motion.return_value = (np.ones(20),24000,[])

    async def test_empty(self):
        self.p.stt.transcribe.return_value = ("","en")
        await self.p.conversation_turn()
        self.p.voice_notice.assert_awaited_once()
        self.p.orchestrator.process_stream.assert_not_called()

    async def test_voice(self):
        self.p.stt.transcribe.return_value = ("Hello Lena","en")
        with patch("voice.pipeline.resolve_device",return_value=9),patch("voice.speech_motion.play_synced",new_callable=AsyncMock) as play:
            await self.p.conversation_turn()
            self.p._set_state.assert_any_await("speaking","Hello there.")
            self.assertEqual(play.await_args.kwargs["device"],9)
            self.p.voice_notice.assert_not_called()

    async def test_manual_enable_then_silence_and_later_speech(self):
        from voice.recorder import AudioRecorder
        p = self.p
        p.mic_enabled.clear()
        p.recorder = AudioRecorder(silence_duration=0.06)
        self.enterContext(patch("voice.vad.session", return_value=None))
        p.stt.transcribe.return_value = ("Hello Lena", "en")
        with patch("voice.recorder.sd.InputStream") as stream, patch("bridge.server.bridge.broadcast", new_callable=AsyncMock):
            await p.set_mic_enabled(True)
            capture = asyncio.create_task(p.listen_once())
            async def wait_state(expected):
                for _ in range(100):
                    if p._set_state.await_args and p._set_state.await_args.args == (expected,):
                        return
                    await asyncio.sleep(.01)
                self.fail(expected)
            try:
                await wait_state("listening")
                await wait_state("idle")
                self.assertTrue(p.mic_enabled.is_set())
                self.assertFalse(capture.done())
                callback = stream.call_args.kwargs["callback"]
                for level in (.05,) * 6:
                    callback(np.full((512,1),level,dtype=np.float32),512,None,None)
                await wait_state("listening")
                for _ in range(2):
                    callback(np.zeros((512,1),np.float32),512,None,None)
                self.assertEqual(await asyncio.wait_for(capture,2),"Hello Lena")
                self.assertFalse(p._announce_input)
            finally:
                await p.set_mic_enabled(False)
                await asyncio.gather(capture,return_exceptions=True)

    async def test_mute_ends_manual_listening(self):
        from voice.recorder import AudioRecorder
        p = self.p
        p.mic_enabled.clear()
        p.recorder = AudioRecorder()
        with patch("voice.recorder.sd.InputStream"), patch("bridge.server.bridge.broadcast", new_callable=AsyncMock):
            await p.set_mic_enabled(True)
            capture = asyncio.create_task(p.listen_once())
            await asyncio.sleep(.1)
            await p.set_mic_enabled(False)
            self.assertIsNone(await asyncio.wait_for(capture,2))
            p._set_state.assert_awaited_with("idle")
            p.stt.transcribe.assert_not_called()
