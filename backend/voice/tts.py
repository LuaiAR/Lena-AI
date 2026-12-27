
"""
English-only Text-to-Speech:
- Primary: Kokoro-82M ONNX (American voice: af_aoede)
- Fallback: Piper TTS (English only)
"""

import io
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np
from core.config import settings
from loguru import logger

# --- Kokoro ONNX (English) ---
KOKORO_AVAILABLE = False
Kokoro = None

try:
    from kokoro_onnx import Kokoro

    KOKORO_AVAILABLE = True
except ImportError as exc:
    logger.warning(f"kokoro-onnx not installed ({exc}).")


# --- Piper TTS (English fallback only) ---
PIPER_AVAILABLE = False
PiperVoice = None
PIPER_DOWNLOAD_MODULE = "piper_tts.download_voices"

try:
    from piper_tts.voice import PiperVoice

    PIPER_AVAILABLE = True
except ImportError:
    try:
        from piper_tts import PiperVoice

        PIPER_AVAILABLE = True
    except ImportError:
        try:
            from piper.voice import PiperVoice

            PIPER_AVAILABLE = True
            PIPER_DOWNLOAD_MODULE = "piper.download_voices"
        except ImportError:
            pass


DEFAULT_KOKORO_VOICE = "af_aoede"
DEFAULT_PIPER_VOICE = "en_GB-cori-high"


class TextToSpeech:
    def __init__(
        self,
        kokoro_voice: str = DEFAULT_KOKORO_VOICE,
        kokoro_speed: float | None = None,
        voice_en: str = DEFAULT_PIPER_VOICE,
        models_dir: Path | None = None,
    ):
        self.kokoro_voice = kokoro_voice
        self.kokoro_speed = settings.TTS_SPEED if kokoro_speed is None else kokoro_speed

        self.kokoro = None

        self.models_dir = models_dir or (
            Path.home() / ".local" / "share" / "piper"
        )
        self.models_dir.mkdir(parents=True, exist_ok=True)

        self.piper_voices = {}

        # Initialize Kokoro for English
        self._init_kokoro()

        # Load Piper only if Kokoro is unavailable
        if self.kokoro is None and PIPER_AVAILABLE:
            try:
                self._load_piper_voice(voice_en)
            except Exception as exc:
                logger.warning(
                    f"Piper English fallback not loaded: {exc}"
                )

        if self.kokoro is None and not self.piper_voices:
            raise RuntimeError(
                "No English TTS engine could be initialized."
            )

        active_engine = (
            f"kokoro({self.kokoro_voice})"
            if self.kokoro
            else "piper"
        )

        logger.info(f"English TTS ready -> {active_engine}")

    def _voice_asset_dirs(self) -> list[Path]:
        here = Path(__file__).resolve().parent

        return [
            here.parent.parent / "assets" / "voice",
            here.parent.parent.parent / "assets" / "voice",
            *map(Path, settings.VOICE_ASSET_DIRS),
            Path.cwd() / "assets" / "voice",
            self.models_dir,
        ]

    def _init_kokoro(self):
        if not KOKORO_AVAILABLE or Kokoro is None:
            return

        for directory in self._voice_asset_dirs():
            model_path = directory / "kokoro-v1.0.onnx"
            voices_path = directory / "voices-v1.0.bin"

            if model_path.exists() and voices_path.exists():
                try:
                    import onnxruntime as ort
                    opts = ort.SessionOptions()
                    opts.intra_op_num_threads = max(1, settings.TTS_THREADS)
                    session = ort.InferenceSession(str(model_path), opts, providers=["CPUExecutionProvider"])
                    self.kokoro = Kokoro.from_session(session, str(voices_path))

                    logger.info(
                        f"Loaded Kokoro English voice: "
                        f"{self.kokoro_voice}"
                    )
                    return

                except Exception as exc:
                    logger.warning(
                        f"Failed to load Kokoro ({exc}); "
                        "will fall back to Piper."
                    )
                    self.kokoro = None
                    return

    def _load_piper_voice(self, voice_name: str):
        possible_paths = [
            self.models_dir / f"{voice_name}.onnx",
            Path.cwd() / f"{voice_name}.onnx",
            Path.home() / ".cache" / "piper" / f"{voice_name}.onnx",
            Path(f"{voice_name}.onnx"),
        ]

        model_path = next(
            (path for path in possible_paths if path.exists()),
            None,
        )

        if model_path is None:
            logger.info(
                f"Downloading Piper English voice '{voice_name}'..."
            )

            subprocess.check_call(
                [
                    sys.executable,
                    "-m",
                    PIPER_DOWNLOAD_MODULE,
                    voice_name,
                ],
                cwd=str(self.models_dir),
            )

            model_path = self.models_dir / f"{voice_name}.onnx"

        self.piper_voices["en"] = PiperVoice.load(
            str(model_path)
        )

        logger.info(
            f"Loaded Piper English fallback: {voice_name}"
        )

    def _synthesize_piper(
        self,
        text: str,
    ) -> tuple[np.ndarray, int]:

        voice = self.piper_voices.get("en")

        if voice is None:
            raise RuntimeError(
                "Piper English voice is not available."
            )

        audio_bytes = io.BytesIO()

        with wave.open(audio_bytes, "wb") as wav_file:
            if hasattr(voice, "synthesize_wav"):
                voice.synthesize_wav(text, wav_file)
            else:
                voice.synthesize(text, wav_file)

        audio_bytes.seek(0)

        with wave.open(audio_bytes, "rb") as wav_file:
            sample_rate = wav_file.getframerate()
            channels = wav_file.getnchannels()
            frames = wav_file.readframes(
                wav_file.getnframes()
            )

            audio = (
                np.frombuffer(frames, dtype=np.int16)
                .astype(np.float32)
                / 32768.0
            )

            if channels > 1:
                audio = audio.reshape(
                    -1,
                    channels,
                ).mean(axis=1)

        return audio, sample_rate

    def synthesize(
        self,
        text: str,
        language: str = "en",
    ) -> tuple[np.ndarray, int]:

        if language != "en":
            raise ValueError(
                f"Unsupported TTS language: {language}. "
                "Only English is currently supported."
            )

        # Primary: Kokoro English
        if self.kokoro is not None:
            samples, sample_rate = self.kokoro.create(
                text,
                voice=self.kokoro_voice,
                speed=self.kokoro_speed,
                lang="en-gb" if self.kokoro_voice.startswith("b") else "en-us",
            )

            return (
                np.asarray(samples, dtype=np.float32),
                int(sample_rate),
            )

        # Fallback: Piper English
        return self._synthesize_piper(text)

    def synthesize_motion(self, text: str):
        from core import trace
        trace.mark("tts_start")
        result = self._synthesize_motion(text)
        trace.mark("tts_end")
        return result

    def _synthesize_motion(self, text: str):
        from .speech_motion import mouth_frames

        if self.kokoro is not None and hasattr(self.kokoro, "create_timed"):
            samples, rate, timings = self.kokoro.create_timed(
                text, voice=self.kokoro_voice, speed=self.kokoro_speed, lang="en-gb" if self.kokoro_voice.startswith("b") else "en-us"
            )
        else:
            samples, rate = self.synthesize(text, "en")
            timings = []
        return samples, rate, mouth_frames(samples, rate, timings, cantarella=True)

    def speak(
        self,
        text: str,
        language: str = "en",
        blocking: bool = True,
    ):
        import sounddevice as sd

        audio, sample_rate = self.synthesize(
            text,
            language=language,
        )

        logger.debug(f"TTS [en]: {text[:60]}...")

        sd.play(audio, sample_rate)

        if blocking:
            sd.wait()
