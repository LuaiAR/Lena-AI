from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
from voice import stt
from voice.english import WakeGate, spoken_prompt


@pytest.mark.parametrize(
    "lang,transcript",
    [("ar", "ما هي عاصمة فرنسا"), ("en", "Hello"), ("ar", "اشرح لي solar energy")],
)
def test_auto_transcription(lang, transcript):
    engine = stt.SpeechToText.__new__(stt.SpeechToText)
    engine.language = None
    engine.model = Mock()
    engine.model.transcribe.return_value = (
        [SimpleNamespace(text=transcript)],
        SimpleNamespace(language=lang, duration=2),
    )
    assert engine.transcribe(np.ones(16000)) == (transcript, lang)
    kwargs = engine.model.transcribe.call_args.kwargs
    assert kwargs["language"] is None and kwargs["task"] == "transcribe"


def test_language_choice(monkeypatch):
    scores = [("th", 0.4), ("ar", 0.35), ("en", 0.25)]
    monkeypatch.setattr(
        stt.BaseWhisperModel, "detect_language", lambda *a, **kw: ("th", 0.4, scores)
    )
    assert (
        stt.WhisperModel.detect_language(stt.WhisperModel.__new__(stt.WhisperModel))[0]
        == "ar"
    )


def test_spoken_policy():
    text = "You are Lena. Match the user's language and level of detail."
    result = spoken_prompt(text)
    assert "English only" in result and "You are Lena" in result
    assert "Match the user's language" not in result
    gate = WakeGate(enabled=True)
    assert gate.accept("يا لينا، كيف الحال؟") == "كيف الحال؟"
    assert gate.accept("Hey Lena, what time is it?") == "what time is it?"


def test_pause_rechecks_language():
    engine = stt.SpeechToText.__new__(stt.SpeechToText)
    engine.language = None
    engine._decode = Mock(
        side_effect=[
            ("What is", SimpleNamespace(language="en")),
            ("الذكاء الاصطناعي", SimpleNamespace(language="ar")),
        ]
    )
    samples = np.concatenate([np.ones(16000), np.zeros(6400), np.ones(16000)])
    assert engine.transcribe(samples) == ("What is الذكاء الاصطناعي", "mixed")
    assert stt.phrase_break(np.zeros(48000), 16000) is None
    assert stt.phrase_break(np.ones(48000), 16000) is None


def test_voice_format_is_scoped():
    from agent.orchestrator import TurnIO
    from voice.english import voice_request

    assert not TurnIO().spoken
    assert voice_request("Good morning") == "Good morning"
    assert "English ONLY" in voice_request("صباح الخير")
    assert voice_request("اشرح GPS").startswith("اشرح GPS")


def test_close_language_scores(monkeypatch):
    scores = [("en", 0.49), ("ar", 0.42)]
    monkeypatch.setattr(
        stt.BaseWhisperModel, "detect_language", lambda *a, **kw: ("en", 0.49, scores)
    )
    assert (
        stt.WhisperModel.detect_language(stt.WhisperModel.__new__(stt.WhisperModel))[0]
        == "ar"
    )
