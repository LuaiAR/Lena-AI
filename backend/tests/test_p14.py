import asyncio
import threading
import time
from unittest.mock import AsyncMock, Mock, patch

import pytest
from core.controls import Control, command
from skills import processes
from voice.pipeline import VoicePipeline


@pytest.mark.parametrize("phrase,expected", [
    ("Stop!", "stop"), ("Lena, please stop.", "stop"), ("cancel that", "stop"),
    ("be quiet", "quiet"), ("wait", "pause"), ("continue", "resume"),
    ("don't stop", None), ("stop the service", None), ("please wait for it", None),
])
def test_control_phrases(phrase, expected):
    assert command(phrase) == expected


def test_silent_workers(monkeypatch):
    monkeypatch.setattr(processes.subprocess, "CREATE_NO_WINDOW", 123, raising=False)
    with patch.object(processes.subprocess, "Popen") as launch:
        for background in (True, False):
            processes.launch(["demo"], None, background)
            assert launch.call_args.kwargs["creationflags"] == 123


@pytest.mark.asyncio
@pytest.mark.parametrize("phrase", ["stop", "be quiet"])
async def test_voice_stops_output(phrase):
    with patch("voice.pipeline.SpeechToText"), patch("voice.pipeline.TextToSpeech"):
        pipe = VoicePipeline(Mock())
    pipe._set_state = AsyncMock()
    pipe.mic_enabled.set()
    gate = Control()
    playing = threading.Event()
    ended = asyncio.Event()
    pipe.tts.synthesize_motion.return_value = ("pcm", 24000, [])
    def clip(stop):
        if playing.wait(.5) and not gate.silent.is_set():
            return 1
        stop.wait(.05)
    pipe.recorder.control_clip = clip
    recognized = []
    def recognize(_):
        recognized.append(time.perf_counter())
        return phrase, "en"
    pipe.stt.transcribe.side_effect = recognize
    async def play(*args, **kwargs):
        playing.set()
        try:
            await asyncio.Event().wait()
        finally:
            ended.set()
    with patch("voice.speech_motion.play_synced", play):
        async with asyncio.timeout(3), pipe.speech_stream(cancel=gate) as feed:
            feed("First sentence. Still talking.")
            await ended.wait()
            assert time.perf_counter() - recognized[0] < .3
    assert gate.is_set() == (phrase == "stop")
    assert gate.silent.is_set()


@pytest.mark.asyncio
async def test_pause_and_resume():
    gate = Control()
    gate.apply("pause")
    waiting = asyncio.create_task(gate.running.wait())
    await asyncio.sleep(0)
    assert not waiting.done()
    gate.apply("resume")
    assert await waiting
    gate.apply("pause")
    gate.set()
    assert gate.running.is_set() and gate.silent.is_set()
