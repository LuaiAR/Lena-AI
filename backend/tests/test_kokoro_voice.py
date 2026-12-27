from unittest.mock import MagicMock

import numpy as np
import pytest


@pytest.mark.parametrize("voice,locale", [(None, "en-us"), ("bf_emma", "en-gb")])
def test_kokoro_voice_and_motion(monkeypatch, tmp_path, voice, locale):
    from voice.tts import TextToSpeech

    engine = MagicMock()
    sound = np.zeros(2400, dtype=np.float32)
    engine.create.return_value = (sound, 24000)
    engine.create_timed.return_value = (sound, 24000, [])
    monkeypatch.setattr(TextToSpeech, "_init_kokoro", lambda self: setattr(self, "kokoro", engine))
    options = {} if voice is None else {"kokoro_voice": voice}
    tts = TextToSpeech(models_dir=tmp_path, **options)
    tts.synthesize("Hello")
    tts.synthesize_motion("Hello")
    for method in (engine.create, engine.create_timed):
        assert method.call_args.kwargs["voice"] == (voice or "af_aoede")
        assert method.call_args.kwargs["lang"] == locale
