"""One batching writer for the application lifetime. Standalone stores stay synchronous."""

import atexit
import threading
from collections import defaultdict

from loguru import logger


class WriteBehind:
    def __init__(self, interval=1.25):
        self.interval = interval
        self.condition = threading.Condition()
        self.pending = defaultdict(list)
        self.thread = None
        self.stopping = False

    def start(self):
        with self.condition:
            if self.thread is None:
                self.stopping = False
                self.thread = threading.Thread(
                    target=self._run, name="lena-writes", daemon=True
                )
                self.thread.start()

    def submit(self, writer, root, item):
        with self.condition:
            if self.thread and not self.stopping:
                self.pending[writer, root].append(item)
                return
        try:
            writer(root, [item])
        except (OSError, ValueError):
            logger.exception("Could not write record in {}", root)

    def _run(self):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.stopping, timeout=self.interval)
                batch, self.pending = self.pending, defaultdict(list)
                final = self.stopping
            for (writer, root), items in batch.items():
                try:
                    writer(root, items)
                except Exception:  # noqa: BLE001 - A failed batch must not stop the other writers.
                    logger.exception(
                        "Could not persist {} records in {}", len(items), root
                    )
            if final:
                return

    def close(self):
        with self.condition:
            thread = self.thread
            if thread is None:
                return
            self.stopping = True
            self.condition.notify_all()
        thread.join()
        with self.condition:
            self.thread = None


writes = WriteBehind()
atexit.register(writes.close)
