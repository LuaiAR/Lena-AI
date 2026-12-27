import threading
from queue import Empty, Full, Queue

import sounddevice as sd


class MicStream:
    def __init__(self):
        self.stream = None
        self.lock = threading.Lock()
        self.subscribers = ()

    def _callback(self, data, frames, clock, status):
        block = data.copy().reshape(-1)
        for target in self.subscribers:
            try:
                target.put_nowait(block)
            except Full:
                try:
                    target.get_nowait()
                except Empty:
                    pass
                target.put_nowait(block)

    def subscribe(self, device=None, cancelled=None):
        target = Queue(maxsize=960)
        with self.lock:
            if cancelled and cancelled():
                return None
            self.subscribers += (target,)
            if self.stream is None:
                try:
                    stream = sd.InputStream(
                        samplerate=16000,
                        channels=1,
                        blocksize=512,
                        dtype="float32",
                        device=device,
                        callback=self._callback,
                    )
                    stream.__enter__()
                    self.stream = stream
                except Exception:
                    self.subscribers = ()
                    raise
        return target

    def unsubscribe(self, target):
        with self.lock:
            self.subscribers = tuple(q for q in self.subscribers if q is not target)

    def close(self):
        with self.lock:
            self.subscribers = ()
            if self.stream is not None:
                stream, self.stream = self.stream, None
                stream.__exit__(None, None, None)
