"""One detector per subscriber. Only the immutable inference session is shared."""

from collections import deque
from functools import lru_cache
from math import ceil
from pathlib import Path

import numpy as np
from loguru import logger

MODEL = Path(__file__).resolve().parents[2] / "assets/voice/silero_vad.onnx"


@lru_cache(maxsize=1)
def session():
    if not MODEL.is_file():
        logger.warning(
            "Silero missing, using adaptive RMS. Run scripts/download_models.py"
        )
        return None
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    return ort.InferenceSession(str(MODEL), options, providers=["CPUExecutionProvider"])


class VAD:
    def __init__(
        self, threshold=0.5, minimum=160, hangover=600, pre_roll=300, energy=0.012
    ):
        self.model = session()
        self.state = np.zeros((2, 1, 128), np.float32)
        self.context = np.zeros(64, np.float32)
        self.threshold = threshold
        self.floor = energy / 3
        self.minimum = ceil(minimum / 32)
        self.hangover = ceil(hangover / 32)
        self.buffer = deque(maxlen=ceil(pre_roll / 32) + self.minimum)
        self.loud = self.quiet = 0
        self.active = False

    def probability(self, frame):
        if self.model is None:
            rms = float(np.sqrt(np.mean(frame**2)))
            score = rms / max(0.006, self.floor * 6)
            if score < 0.5:
                self.floor += 0.05 * (rms - self.floor)
            return min(1.0, score)
        data = np.concatenate((self.context, frame))[None, :]
        prob, self.state = self.model.run(
            None,
            {
                "input": data,
                "state": self.state,
                "sr": np.array(16000, np.int64),
            },
        )
        self.context = frame[-64:]
        return float(prob.item())

    def feed(self, frame):
        voiced = self.probability(frame) >= self.threshold
        if not self.active:
            self.buffer.append(frame)
            self.loud = self.loud + 1 if voiced else 0
            if self.loud >= self.minimum:
                self.active = True
                return "start"
        else:
            self.quiet = 0 if voiced else self.quiet + 1
            if self.quiet >= self.hangover:
                return "end"
