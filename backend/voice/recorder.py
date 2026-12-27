import time
from collections.abc import Callable
from queue import Empty

import numpy as np
import sounddevice as sd
from core import trace
from core.config import settings

from .mic import MicStream
from .vad import VAD, session


def resolve_device(kind):
    name = {
        "input": settings.AUDIO_INPUT_DEVICE,
        "output": settings.AUDIO_OUTPUT_DEVICE,
    }[kind].strip()
    if not name:
        return None
    for index, device in enumerate(sd.query_devices()):
        if (
            name.casefold() in device["name"].casefold()
            and device.get(f"max_{kind}_channels", 0) > 0
        ):
            return index
    raise RuntimeError(f"No audio {kind} device matching {name!r}")


class AudioRecorder:
    def __init__(
        self,
        sample_rate: int = 16000,
        channels: int = 1,
        silence_threshold: float = 0.012,
        silence_duration: float | None = None,
        max_record_seconds: float = 30.0,
        pre_speech_buffer: float = 0.3,
        device: int | str | None = None,
        mic=None,
    ):
        if sample_rate != 16000 or channels != 1:
            raise ValueError("VAD requires mono 16 kHz input")
        self.mic = mic or MicStream()
        self.persistent = mic is not None
        self.pending = None
        self.sample_rate = sample_rate
        self.channels = channels
        self.silence_threshold = silence_threshold
        self.silence_duration = (
            settings.VAD_HANGOVER_MS / 1000
            if silence_duration is None
            else silence_duration
        )
        self.max_record_seconds = max_record_seconds
        self.pre_speech_buffer = pre_speech_buffer
        self.device = device

    def list_devices(self):
        print(sd.query_devices())

    def _subscribe(self, cancelled=None):
        return self.mic.subscribe(
            resolve_device("input") if self.device is None else self.device, cancelled
        )

    def close(self):
        self.mic.close()
        self.pending = None

    def control_clip(self, stop):
        """Short, local command utterance on a separate mic subscription."""
        from skills.approval import broker
        source = self._subscribe(stop.is_set)
        if source is None:
            return None
        detector = VAD(threshold=.65, minimum=64, hangover=224, pre_roll=192)
        frames = []
        try:
            while not stop.is_set():
                try:
                    frame = source.get(timeout=.032)
                except Empty:
                    continue
                if broker.pending:
                    return None
                event = detector.feed(frame)
                if event == "start":
                    frames = list(detector.buffer)
                elif frames:
                    frames.append(frame)
                    if event == "end":
                        return np.concatenate(frames) if len(frames) <= 70 else None
                    if len(frames) > 70:
                        return None
        finally:
            self.mic.unsubscribe(source)

    def watch_barge(self, stop):
        from skills.approval import broker
        # Keep the conservative window for the less selective RMS fallback.
        detector = VAD(0.8, 160 if session() is not None else 400, self.silence_duration * 1000)
        source = self._subscribe(stop.is_set)
        if source is None:
            return False
        try:
            while not stop.is_set():
                try:
                    frame = source.get(timeout=0.032)
                except Empty:
                    continue
                if broker.pending:
                    detector.buffer.clear()
                    detector.loud = 0
                    continue
                if detector.feed(frame) == "start" and not stop.is_set():
                    # Keep this subscription alive through playback teardown.
                    self.pending = source, detector
                    return True
        finally:
            if not self.pending or self.pending[0] is not source:
                self.mic.unsubscribe(source)
        return False

    def record_until_silence(
        self, on_speech_start: Callable | None = None, *, cancelled=None, on_wait=None
    ) -> np.ndarray:
        empty = np.empty(0, dtype=np.float32)
        if cancelled and cancelled():
            return empty
        if self.pending:
            (source, detector), self.pending = self.pending, None
            detector.threshold = 0.5
        else:
            detector = VAD(
                hangover=self.silence_duration * 1000,
                pre_roll=self.pre_speech_buffer * 1000,
                energy=self.silence_threshold,
            )
            source = self._subscribe(cancelled if self.persistent else None)
            if source is None:
                return empty
        recorded = []

        def begin():
            recorded.extend(detector.buffer)
            trace.mark("speech_start")
            if on_speech_start:
                on_speech_start()

        try:
            if detector.active:
                begin()
            elif on_wait:
                on_wait(True)
                deadline = time.monotonic() + self.silence_duration
            while not cancelled or not cancelled():
                if not detector.active and on_wait and time.monotonic() >= deadline:
                    on_wait(False)
                    on_wait = None
                try:
                    frame = source.get(timeout=0.032)
                except Empty:
                    continue
                event = detector.feed(frame)
                if event == "start":
                    begin()
                elif detector.active:
                    recorded.append(frame)
                    if detector.quiet == 1:
                        trace.mark("speech_end", overwrite=True)
                    if (
                        event == "end"
                        or len(recorded) * 512
                        >= self.sample_rate * self.max_record_seconds
                    ):
                        trace.mark("speech_end", overwrite=not detector.quiet)
                        break
            else:
                return empty
        finally:
            self.mic.unsubscribe(source)
            if not self.persistent:
                self.close()

        audio = np.concatenate(recorded)
        max_val = float(np.max(np.abs(audio)))
        if max_val >= self.silence_threshold:
            audio = audio / max_val * 0.9

        return audio.astype(np.float32)
