"""Commitment ledger. Single-writer SQLite queue, mirrors core/turns_db.py.

Promises Lena makes across sessions live here. The writer thread is the only
writer; readers open their own connections and wait for the queue to drain.
"""
import atexit
import queue
import re
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path

from core.config import settings
from loguru import logger


def _covers(text, needle):
    """True if every meaningful word of needle appears in text.

    Words of 5+ chars match by 5-char prefix ("verified" ~ "verify",
    "cleaning" ~ "clean"); shorter words must appear exactly. A needle with
    no words of 5+ chars never matches, so bare pronouns can't close anything.
    """
    nw = re.findall(r"[a-z0-9']+", needle.lower())
    long_nw = [w for w in nw if len(w) >= 5]
    if not long_nw:
        return False
    tw = set(re.findall(r"[a-z0-9']+", text.lower()))
    long_tw = {t for t in tw if len(t) >= 5}
    for w in long_nw:
        if w in tw:
            continue
        if not any(t.startswith(w[:5]) or w.startswith(t[:5]) for t in long_tw):
            return False
    return True


class CommitmentsDB:
    def __init__(self, root):
        self.path = Path(root) / "commitments.sqlite"
        self.queue = queue.Queue()
        self.lock = threading.Lock()
        self.closed = False
        self.thread = threading.Thread(target=self._write, daemon=True, name="commitments")
        self.thread.start()

    def add(self, session, text):
        text = (text or "").strip()
        if not text:
            return
        with self.lock:
            if self.closed:
                raise RuntimeError("Ledger closed")
            self.queue.put((time.time(), session, text))

    def _write(self):
        # One connection per item, closed immediately after: no long-lived
        # file handle, so temp-directory teardown never trips Windows locks.
        while True:
            item = self.queue.get()
            try:
                if item is None:
                    return
                self._append(*item)
            except (OSError, sqlite3.Error, TypeError, ValueError):
                logger.exception("Commitment write failed")
            finally:
                self.queue.task_done()

    def _append(self, ts, session, text):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db:
            with db:
                db.execute("PRAGMA journal_mode=WAL")
                if db.execute("PRAGMA user_version").fetchone()[0] not in (0, 1):
                    raise ValueError("Unsupported commitments version")
                db.execute("""CREATE TABLE IF NOT EXISTS commitments(
                    id INTEGER PRIMARY KEY, ts REAL, session TEXT, text TEXT,
                    status TEXT DEFAULT 'open', resolved_at REAL)""")
                db.execute("CREATE INDEX IF NOT EXISTS idx_commitments_status ON commitments(status)")
                db.execute("PRAGMA user_version=1")
                dupe = db.execute(
                    "SELECT 1 FROM commitments WHERE status='open' AND lower(text)=lower(?)",
                    (text,)).fetchone()
                if not dupe:
                    db.execute("INSERT INTO commitments(ts, session, text) VALUES(?,?,?)",
                               (ts, session, text))

    def open_items(self, limit=10, max_age_days=14):
        """Open commitments, newest first. Stale ones are marked and excluded."""
        self.queue.join()
        cutoff = time.time() - max(0, max_age_days) * 86400
        try:
            with closing(sqlite3.connect(self.path)) as db:
                db.row_factory = sqlite3.Row
                with db:
                    db.execute("UPDATE commitments SET status='stale' WHERE status='open' AND ts < ?", (cutoff,))
                rows = db.execute(
                    """SELECT id, ts, session, text FROM commitments
                       WHERE status='open' ORDER BY ts DESC LIMIT ?""", (max(0, limit),)).fetchall()
                return [dict(r) for r in rows]
        except sqlite3.Error:
            return []

    def resolve(self, needle, status="resolved"):
        """Best-effort close of open items whose text contains needle (case-insensitive).

        Falls back to word coverage when the exact substring misses, so tense
        variants still match: "verified the checksums" closes
        "I will verify the checksums later."
        """
        needle = (needle or "").strip()
        if not needle:
            return 0
        self.queue.join()
        try:
            with closing(sqlite3.connect(self.path)) as db:
                db.row_factory = sqlite3.Row
                with db:
                    cur = db.execute(
                        """UPDATE commitments SET status=?, resolved_at=?
                           WHERE status='open' AND lower(text) LIKE lower(?)""",
                        (status, time.time(), f"%{needle}%"))
                    if cur.rowcount:
                        return cur.rowcount
                    rows = db.execute(
                        "SELECT id, text FROM commitments WHERE status='open'").fetchall()
                    ids = [r["id"] for r in rows if _covers(r["text"], needle)]
                    if ids:
                        db.executemany(
                            "UPDATE commitments SET status=?, resolved_at=? WHERE id=?",
                            [(status, time.time(), i) for i in ids])
                    return len(ids)
        except sqlite3.Error:
            # Ledger untouched (no table yet) -> nothing to close.
            return 0

    def oldest_open(self):
        """The single oldest still-open commitment, or None."""
        self.queue.join()
        try:
            with closing(sqlite3.connect(self.path)) as db:
                db.row_factory = sqlite3.Row
                row = db.execute(
                    """SELECT id, ts, session, text FROM commitments
                       WHERE status='open' ORDER BY ts ASC LIMIT 1""").fetchone()
                return dict(row) if row else None
        except sqlite3.Error:
            return None

    def count_open(self):
        self.queue.join()
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("SELECT COUNT(*) FROM commitments WHERE status='open'").fetchone()[0]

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
            _instance = CommitmentsDB(settings.DATA_DIR)
        return _instance


def add(session, text):
    _store().add(session, text)


def open_items(limit=10, max_age_days=14):
    try:
        return _store().open_items(limit, max_age_days)
    except (sqlite3.Error, OSError):
        return []


def resolve(needle, status="resolved"):
    return _store().resolve(needle, status)


def oldest_open():
    try:
        return _store().oldest_open()
    except (sqlite3.Error, OSError):
        return None


@atexit.register
def close():
    global _instance
    with _lock:
        if _instance:
            _instance.close()
            _instance = None


if __name__ == "__main__":
    # Usage: python -m core.commitments_db list | resolve <substring>
    import json
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else "list"
    if cmd == "list":
        print(json.dumps(open_items(limit=50, max_age_days=365), indent=2, ensure_ascii=False))
    elif cmd == "resolve" and len(sys.argv) > 2:
        print(f"resolved: {resolve(' '.join(sys.argv[2:]))}")
    else:
        print(__doc__)
