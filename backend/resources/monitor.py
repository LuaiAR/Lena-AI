"""Blocking probes and waits run only on worker threads."""
import os
import queue
import subprocess
import sys
import threading
import time
from contextlib import contextmanager

import psutil
from loguru import logger
from core.config import settings

# Provisional policy, to be calibrated by the benchmark phase.
MIN_RAM_MIB = 1536
MIN_VRAM_MIB = 512
PAUSE_VOICE = {"listening", "thinking", "speaking"}
RECHECK_SECONDS = 1
CACHE_SECONDS = 5


class Monitor:
    def __init__(self):
        self.lock = threading.Lock()
        self.probe_lock = threading.Lock()
        self.counts = {"turn": 0, "vision": 0}
        self.cached = None
        self.warned = False
        self.publisher = None
        self.transitions = queue.SimpleQueue()
        self.last_busy = None

    @contextmanager
    def activity(self, kind):
        with self.lock:
            self.counts[kind] += 1
        self.changed()
        try:
            yield
        finally:
            with self.lock:
                self.counts[kind] -= 1
            self.changed()

    def _busy(self):
        bridge = getattr(sys.modules.get("bridge.server"), "bridge", None)
        return any(self.counts.values()) or getattr(bridge, "current_state", "idle") in PAUSE_VOICE

    def busy(self):
        with self.lock:
            return self._busy()

    def changed(self):
        with self.lock:
            busy = self._busy()
            if self.publisher and busy != self.last_busy:
                self.last_busy = busy
                self.transitions.put(busy)

    def publish(self):
        """Publish state transitions without doing marker I/O on the event loop."""
        marker = settings.DATA_DIR / "resources" / f"{os.getpid()}.busy"

        def loop():
            while True:
                busy = self.transitions.get()
                try:
                    if busy:
                        marker.parent.mkdir(parents=True, exist_ok=True)
                        marker.touch()
                    else:
                        marker.unlink(missing_ok=True)
                except OSError as exc:
                    logger.warning("Unable to publish resource state: {}", exc)

        with self.lock:
            if self.publisher is None:
                self.publisher = threading.Thread(target=loop, daemon=True, name="resource-state")
                self.publisher.start()
        self.changed()

    def sample(self):
        with self.probe_lock:
            if self.cached and time.monotonic() - self.cached[0] < CACHE_SECONDS:
                return self.cached[1]
            ram = psutil.virtual_memory().available // (1024**2)
            gpu = None
            try:
                result = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.free,memory.total",
                                         "--format=csv,noheader,nounits"],
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                                        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=2, check=True)
                name, free, total = result.stdout.splitlines()[0].rsplit(",", 2)
                gpu = (name.strip(), int(free), int(total))
            except (OSError, subprocess.SubprocessError, ValueError, IndexError):
                pass
            self.cached = (time.monotonic(), (ram, gpu))
            return ram, gpu

    def pressure(self):
        ram, gpu = self.sample()
        low = ram < MIN_RAM_MIB or (gpu is not None and gpu[1] < MIN_VRAM_MIB)
        if low and not self.warned:
            logger.warning("Memory pressure. Deferring background work and using keyword search.")
        self.warned = low
        return low

    def can_run_background(self):
        if self.busy():
            return False
        if self.publisher is None:
            for marker in (settings.DATA_DIR / "resources").glob("*.busy"):
                try:
                    # Long turns no longer refresh mtime. Ignore dead or recycled PIDs.
                    if psutil.Process(int(marker.stem)).create_time() <= marker.stat().st_mtime + 1:
                        return False
                except (OSError, ValueError, psutil.Error):
                    continue
        return not self.pressure() and not self.busy()

    def wait(self):
        while not self.can_run_background():
            time.sleep(RECHECK_SECONDS)


monitor = Monitor()


def can_run_background():
    return monitor.can_run_background()
