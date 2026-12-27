import threading
from queue import Queue
from unittest.mock import Mock, patch

import numpy as np
import pytest
from voice.recorder import AudioRecorder
from voice.vad import VAD


@pytest.mark.parametrize("has_model,minimum", [(True, 5), (False, 13)])
def test_barge_requires_contiguous_speech(has_model, minimum):
    recorder = AudioRecorder(mic=Mock())
    source = Queue()
    values = [0.95] * (minimum - 1) + [0.1] + [0.95] * minimum
    for _ in values:
        source.put(np.zeros(512, dtype=np.float32))
    stop = threading.Event()
    timer = threading.Timer(2, stop.set)
    timer.start()
    try:
        with patch.object(recorder, "_subscribe", return_value=source), \
             patch("voice.recorder.session", return_value=object() if has_model else None), \
             patch("voice.vad.session", return_value=None), \
             patch.object(VAD, "probability", side_effect=values):
            assert recorder.watch_barge(stop)
            assert source.empty()
    finally:
        timer.cancel()
        recorder.close()
