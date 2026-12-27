import numpy as np
import pytest

from agent.planning import simple_action
from core.config import settings
from voice import vad
from voice.stt import phrase_break


def test_explicit_web_search():
    assert simple_action("Search the web for Python official documentation.")[0] == "search_web"
    assert not simple_action("Search the web for news and save it.")
    assert not simple_action("Search my files for news.")


@pytest.mark.parametrize("reverse", [False, True])
def test_short_name_pause_with_edge_noise(reverse):
    frames = np.repeat([1., 0., 1., 0., 1.], [2, 26, 14, 20, 60])
    audio = np.repeat(frames, 320)
    cut = phrase_break(audio[::-1] if reverse else audio, 16000)
    assert cut == (70 if reverse else 52) * 320


def test_ignore_short_noise_burst():
    assert phrase_break(np.repeat([1., 0., 1.], [3200, 9600, 24000]), 16000) is None


def test_endpoint_allows_seventeen_quiet_frames(monkeypatch):
    monkeypatch.setattr(vad, "session", lambda: None)
    detector = vad.VAD(hangover=settings.model_fields["VAD_HANGOVER_MS"].default)
    loud, quiet = np.ones(512), np.zeros(512)
    for _ in range(detector.minimum):
        detector.feed(loud)
    assert detector.active
    for _ in range(17):
        assert detector.feed(quiet) is None
    detector.feed(loud)
    for _ in range(17):
        assert detector.feed(quiet) is None
    assert detector.feed(quiet) == "end"


def test_replay_stops_at_endpoint(monkeypatch):
    import importlib.util
    from pathlib import Path
    from faster_whisper import audio

    path = Path(__file__).resolve().parents[2] / "scripts" / "bench_latency.py"
    spec = importlib.util.spec_from_file_location("bench_latency", path)
    bench = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bench)
    monkeypatch.setattr(vad, "session", lambda: None)
    clip = np.repeat([1., 0., 1.], [512*10, 512*30, 512*10])
    monkeypatch.setattr(audio, "decode_audio", lambda *a, **kw: clip)
    delay, samples = bench.endpoint("fixture.wav")
    assert delay == pytest.approx(.576)
    assert samples.size == 28 * 512
