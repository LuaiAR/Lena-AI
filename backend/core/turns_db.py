"""Local SQLite turn history. One writer per running application."""
import atexit
import json
import queue
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path

from core.config import settings
from loguru import logger


class TurnsDB:
    def __init__(self, root):
        self.path = Path(root) / "turns.sqlite"
        self.queue = queue.Queue()
        self.lock = threading.Lock()
        self.closed = False
        self.thread = threading.Thread(target=self._write, daemon=True, name="turn-history")
        self.thread.start()

    def add_turn(self, session, user, assistant, receipts, trace):
        with self.lock:
            if self.closed:
                raise RuntimeError("History closed")
            self.queue.put((time.time(), session, user, assistant, receipts, trace))

    def _write(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(self.path)) as db:
                db.execute("PRAGMA journal_mode=WAL")
                if db.execute("PRAGMA user_version").fetchone()[0] not in (0, 1):
                    raise ValueError("Unsupported history version")
                db.execute("""CREATE TABLE IF NOT EXISTS turns(
                    id INTEGER PRIMARY KEY, ts REAL, session TEXT, user TEXT,
                    assistant TEXT, receipts TEXT, trace TEXT)""")
                db.execute("PRAGMA user_version=1")
                while True:
                    item = self.queue.get()
                    try:
                        if item is None:
                            return
                        ts, session, user, answer, receipts, trace = item
                        summary = [{k: r[k] for k in ("tool", "status", "detail", "attempt", "seq",
                                    "purpose", "started", "ms", "input", "output", "advice", "exit_code",
                                    "retry_of", "recovered") if k in r}
                                   for r in receipts]
                        with db:
                            db.execute("INSERT INTO turns VALUES(NULL,?,?,?,?,?,?)",
                                       (ts, session, user, answer, json.dumps(summary), json.dumps(trace)))
                    except (sqlite3.Error, TypeError, ValueError):
                        logger.exception("Turn history write failed")
                    finally:
                        self.queue.task_done()
        except (OSError, sqlite3.Error, ValueError):
            logger.exception("Turn history unavailable")
            with self.lock:
                self.closed = True
                while not self.queue.empty():
                    self.queue.get_nowait()
                    self.queue.task_done()

    def history(self, limit=50, before_id=None):
        self.queue.join()
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("""SELECT * FROM turns WHERE (? IS NULL OR id < ?)
                                 ORDER BY id DESC LIMIT ?""", (before_id, before_id, max(0, limit)))
            return [dict(dict(r), receipts=json.loads(r["receipts"]), trace=json.loads(r["trace"]))
                    for r in rows]

    def close(self):
        with self.lock:
            if not self.closed:
                self.closed = True
                self.queue.put(None)
        self.thread.join()


_instance = None
_lock = threading.Lock()


def _store():
    global _instance
    with _lock:
        if _instance is None:
            _instance = TurnsDB(settings.DATA_DIR)
        return _instance


def add_turn(session, user, assistant, receipts, trace):
    _store().add_turn(session, user, assistant, receipts, trace)


def history(limit=50, before_id=None):
    return _store().history(limit, before_id)


@atexit.register
def close():
    global _instance
    with _lock:
        if _instance:
            _instance.close()
            _instance = None
