"""
Arabic and English speech recognition using faster-whisper.
"""

import os
import sys
import time
from pathlib import Path

import numpy as np
from core.config import settings
from loguru import logger
from resources.monitor import monitor

try:
    from faster_whisper import WhisperModel as BaseWhisperModel

    class WhisperModel(BaseWhisperModel):
        def detect_language(self, *args, **kwargs):
            # Keep Whisper's encoder pass and constrain its ranked language tokens.
            _, _, scores = super().detect_language(*args, **kwargs)
            lang, confidence = next(item for item in scores if item[0] in ("ar", "en"))
            # English decoding tends to transliterate Arabic during close calls.
            arabic = dict(scores).get("ar", 0)
            if lang == "en" and arabic >= 0.2 and arabic >= confidence * 0.6:
                return "ar", arabic, scores
            return lang, confidence, scores

    FASTER_WHISPER_AVAILABLE = True
except ImportError:
    FASTER_WHISPER_AVAILABLE = False
    logger.warning("faster-whisper not installed. STT will not work.")


def phrase_break(audio, rate):
    """At most one split, with voiced material on both sides of a real pause."""
    step = rate // 50
    if len(audio) < 2 * rate:
        return None
    peaks = np.max(np.abs(audio[: len(audio) // step * step].reshape(-1, step)), axis=1)
    voiced = np.flatnonzero(peaks > max(0.009, peaks.max() * 0.035))
    if len(voiced) < 32:
        return None
    gaps = np.diff(voiced)
    # Ignore edge noise when choosing a pause. Allow a short name beside a longer phrase.
    counts = np.arange(1, len(voiced))
    shorter = np.minimum(counts, len(voiced) - counts)
    eligible = np.where((shorter >= 12) & (len(voiced) - shorter >= 20), gaps, 0)
    k = int(np.argmax(eligible))
    if eligible[k] >= 17:
        return int((voiced[k] + voiced[k + 1] + 1) * step // 2)
    return None


class SpeechToText:
    def __init__(
        self,
        model_size: str | None = None,
        device: str = "auto",
        compute_type: str | None = None,
        language: str | None = None,
    ):
        if not FASTER_WHISPER_AVAILABLE:
            raise RuntimeError(
                "faster-whisper is not installed. Run: pip install faster-whisper"
            )

        self.language = language
        auto = device == "auto"
        if auto:
            import ctranslate2

            _, gpu = monitor.sample()
            device = (
                "cuda"
                if gpu and gpu[1] >= 2048 and ctranslate2.get_cuda_device_count()
                else "cpu"
            )
        if device == "cuda" and os.name == "nt":
            root = Path(sys.prefix) / "Lib/site-packages/nvidia"
            bins = [
                str(root / name / "bin") for name in ("cublas", "cudnn", "cuda_nvrtc")
            ]
            os.environ["PATH"] = os.pathsep.join(bins + [os.environ["PATH"]])

        def load(target):
            cuda = target == "cuda"
            self.model_size = model_size or settings.STT_MODEL or "small"
            precision = compute_type or ("int8_float16" if cuda else "int8")
            logger.info("Whisper {} on {} ({})", self.model_size, target, precision)
            self.model = WhisperModel(
                self.model_size, device=target, compute_type=precision
            )
            self.transcribe(np.zeros(16000, dtype=np.float32))

        try:
            load(device)
        except (RuntimeError, OSError) as exc:
            if not auto or device != "cuda":
                raise
            logger.warning("CUDA STT unavailable: {}, falling back to CPU", exc)
            self.model = None
            load("cpu")

    def transcribe(
        self, audio: np.ndarray, sample_rate: int = 16000, language: str | None = None
    ) -> tuple[str, str]:
        start = time.perf_counter()
        # A language change after a pause can otherwise be rendered as phonetic English.
        if isinstance(audio, np.ndarray) and not (language or self.language):
            cut = phrase_break(audio, sample_rate)
            if cut:
                left, first = self._decode(audio[:cut], None)
                right, second = self._decode(audio[cut:], None)
                if left and right and first.language != second.language:
                    return left + " " + right, "mixed"
        text, info = self._decode(audio, language or self.language)
        logger.info(
            "STT real-time factor {:.3f}",
            (time.perf_counter() - start) / max(info.duration, 0.001),
        )
        return text, info.language

    def _decode(self, audio, language):
        segments, info = self.model.transcribe(
            audio,
            language=language,
            beam_size=3,
            task="transcribe",
            vad_filter=False,
            without_timestamps=False,
            condition_on_previous_text=False,
            initial_prompt=", ".join(["Lena", "لينا", *settings.STT_VOCABULARY]),
        )
        text = " ".join(segment.text.strip() for segment in segments).strip()
        return text, info

    def transcribe_file(
        self, path: str, language: str | None = None
    ) -> tuple[str, str]:
        return self.transcribe(path, language=language)
