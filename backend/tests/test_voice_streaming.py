import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import numpy as np
import pytest
from core import trace
from core.config import settings
from voice.english import SentenceStreamer
from voice.mic import MicStream
from voice.pipeline import VoicePipeline
from voice.recorder import AudioRecorder
from voice.vad import VAD


@pytest.mark.parametrize(
    "pieces,expected,tail",
    [
        (
            ["Dr.", " Fox paid 3.", "50 dollars.", " Next"],
            ["Dr. Fox paid 3.50 dollars."],
            ["Next"],
        ),
        (["Hi, ", "there!"], ["Hi, there!"], []),
        (["x" * 40 + ",", "y" * 42 + ";"], ["x" * 40 + ","], ["y" * 42 + ";"]),
        (["a" * 42 + "; more"], ["a" * 42 + ";"], ["more"]),
        (
            ["Hello. \x60\x60", "\x60secret!", "\x60\x60\x60 Bye."],
            ["Hello.", "Bye."],
            [],
        ),
    ],
)
def test_boundaries(pieces, expected, tail):
    stream = SentenceStreamer()
    assert [chunk for delta in pieces for chunk in stream.feed(delta)] == expected
    assert stream.flush() == tail


def test_endpoint():
    with patch("voice.vad.session", return_value=None):
        vad = VAD()
    rng = np.random.default_rng(37)
    silence = np.zeros(512, np.float32)
    tone = (0.09 * np.sin(np.arange(512) / 5)).astype(np.float32)
    for _ in range(25):
        assert vad.feed(rng.normal(0, 0.001, 512).astype(np.float32)) is None
    assert [vad.feed(tone) for _ in range(5)] == [None] * 4 + ["start"]
    assert len(vad.buffer) == 15
    assert np.max(vad.buffer[0]) < 0.01
    assert [vad.feed(silence) for _ in range(19)] == [None] * 18 + ["end"]
    assert abs(vad.quiet * 32 - 600) <= 32


@pytest.mark.parametrize("silence, frames", [(None, 41), (0.6, 42)])
def test_handoff(silence, frames):
    mic = MicStream()
    recorder = AudioRecorder(mic=mic, silence_duration=silence)
    with (
        patch("voice.mic.sd.InputStream") as stream,
        patch("voice.vad.session", return_value=None),
        patch.object(
            VAD, "probability", side_effect=[0.7] * 10 + [0.9] * 13 + [0] * 19
        ),
    ):

        def send():
            for _ in range(42):
                stream.call_args.kwargs["callback"](
                    np.ones((512, 1), np.float32), 512, None, None
                )

        stream.return_value.__enter__.side_effect = send
        assert recorder.watch_barge(threading.Event())
        assert recorder.record_until_silence().size == frames * 512
        mic.unsubscribe(mic.subscribe())
        assert stream.call_count == 1
        assert not mic.subscribers
        mic.close()


@pytest.fixture
def pipe():
    with patch("voice.pipeline.SpeechToText"), patch("voice.pipeline.TextToSpeech"):
        p = VoicePipeline(SimpleNamespace(process_stream=AsyncMock()))
    p._set_state = AsyncMock()
    p.voice_notice = AsyncMock()
    p.tts.synthesize_motion.side_effect = lambda text: (text, 24000, [])
    return p


@pytest.mark.asyncio
async def test_prefetch(pipe):
    second = threading.Event()
    order = []

    def synth(text):
        if text == "Second.":
            second.set()
        return text, 24000, []

    async def play(text, *args, **kwargs):
        order.append(text)
        assert await asyncio.to_thread(second.wait, 2)

    pipe.tts.synthesize_motion.side_effect = synth
    with patch("voice.speech_motion.play_synced", play):
        await pipe.speak("First. Second.")
    assert order == ["First.", "Second."]


@pytest.mark.asyncio
async def test_barge(pipe, monkeypatch):
    monkeypatch.setattr(settings, "VOICE_BARGE_IN", True)
    pipe.mic_enabled.set()
    cancel = asyncio.Event()
    q = asyncio.Queue()
    for _ in range(10):
        q.put_nowait("Talk.")
    playing = threading.Event()
    pipe.recorder.watch_barge = lambda stop: playing.wait(2)

    async def play(*args, **kwargs):
        playing.set()
        await asyncio.Event().wait()

    with patch("voice.speech_motion.play_synced", play):
        await asyncio.wait_for(pipe.speak_stream(q, cancel=cancel), 3)
    assert cancel.is_set() and q.empty() and not pipe._speech_lock.locked()
    pipe._set_state.assert_any_await("interrupted")


@pytest.mark.asyncio
async def test_toggle_and_notice(pipe):
    with patch("bridge.server.bridge.broadcast", new_callable=AsyncMock):
        await pipe.speak("\u0645\u0631\u062d\u0628\u0627. \u0644\u0646\u0627.")
        pipe.voice_notice.assert_awaited_once()
        cancel = asyncio.Event()
        async with pipe.speech_stream(cancel=cancel):
            await pipe.set_mic_enabled(True)
        assert cancel.is_set()


@pytest.mark.asyncio
async def test_ack(pipe):
    await pipe.prepare_acknowledgements()
    assert len(pipe._acks) == 4
    t = trace.Trace()
    t.marks["tool_start"] = -1.21
    token = trace.current_trace.set(t)
    try:
        spoken = []
        first = asyncio.Event()

        async def play(text, *args, **kwargs):
            spoken.append(text)
            first.set()

        with patch("voice.speech_motion.play_synced", play):
            for _ in range(2):
                first.clear()
                async with pipe.speech_stream():
                    await asyncio.wait_for(first.wait(), 2)
        assert len(spoken) == 2 and spoken[0] != spoken[1]
        assert pipe.tts.synthesize_motion.call_count == 4
    finally:
        trace.current_trace.reset(token)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "phrase,keep",
    [
        ("bye", True),
        ("exit", True),
        ("Quit!", True),
        ("Goodbye Lena.", False),
        ("exit lena", False),
    ],
)
async def test_shutdown(pipe, phrase, keep):
    pipe.listen_once = AsyncMock(return_value=phrase)
    pipe.speak = AsyncMock()
    assert await pipe._conversation_turn() is keep
    assert pipe.orchestrator.process_stream.called == keep


@pytest.mark.parametrize(
    "free,device,name", [(2047, "cpu", "small"), (2048, "cuda", "small")]
)
def test_auto_stt(free, device, name, monkeypatch):
    from voice.stt import SpeechToText

    monkeypatch.setattr(settings, "STT_MODEL", "")
    monkeypatch.setattr(settings, "STT_VOCABULARY", ["Ada"])
    with (
        patch("voice.stt.monitor.sample", return_value=(0, ("gpu", free, 12288))),
        patch("ctranslate2.get_cuda_device_count", return_value=1),
        patch("voice.stt.WhisperModel") as model,
    ):
        model.return_value.transcribe.return_value = ([], SimpleNamespace(duration=1, language="en"))
        SpeechToText()
        assert model.call_args.args == (name,)
        assert model.call_args.kwargs["device"] == device
        warm = model.return_value.transcribe.call_args
        assert (
            warm.args[0].size == 16000 and warm.kwargs["initial_prompt"] == "Lena, لينا, Ada"
        )


@pytest.mark.asyncio
async def test_ack_bypasses_busy_synthesizer(pipe):
    await pipe.prepare_acknowledgements()
    busy = threading.Event()
    release = threading.Event()
    order = []
    turn = trace.Trace()

    def slow(text):
        busy.set()
        release.wait(3)
        return text, 24000, []

    async def play(text, *args, **kwargs):
        order.append(text)
        release.set()

    pipe.tts.synthesize_motion.side_effect = slow
    token = trace.current_trace.set(turn)
    try:
        with patch("voice.speech_motion.play_synced", play):
            async with pipe.speech_stream() as feed:
                feed("Result.")
                assert await asyncio.to_thread(busy.wait, 1)
                turn.marks["tool_start"] = -1.21
        assert order[0] in pipe._acks
        assert order[1:] == ["Result."]
    finally:
        trace.current_trace.reset(token)
        release.set()
