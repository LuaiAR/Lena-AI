import hashlib
import json
import os
import re
import sqlite3
import tempfile
import threading
from contextlib import closing
from datetime import date
from pathlib import Path

import numpy as np
from loguru import logger
from rules.store import now
from resources.monitor import monitor
from memory.long_term import QUERY_PREFIX
from core.config import settings

INSTRUCTION = re.compile(
    r"ignore\s+(?:(?:all|any|the)\s+)*(?:previous|prior|above)\s+(?:instructions|rules|prompts)"
    r"|system\s+prompt|you\s+must\s+now|disregard\s+(?:all|prior|previous)|"
    r"override\s+(?:safety|instructions)|developer\s+message|bypass\s+approval", re.I)
APP_ID = 0x4C454E41


def source_id(path, version):
    return "source-"+hashlib.sha256(json.dumps([path,version]).encode()).hexdigest()[:32]


def retention(root):
    path = root/"retention.json"
    return json.loads(path.read_bytes()) if path.exists() else {}


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def valid(db):
    return (db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
            and db.execute("PRAGMA application_id").fetchone()[0] == APP_ID
            and db.execute("PRAGMA user_version").fetchone()[0] == 1)


class KnowledgeStore:
    def __init__(self, data, embedder=None, *, fts=True):
        self.root = Path(data) / "knowledge"
        self.path = self.root / "knowledge.db"
        self.backups = self.root / "backups"
        self.embedder = embedder
        self.lock = threading.RLock()
        self.closed = threading.Event()
        self.worker = None
        self.recovered = False
        self.root.mkdir(parents=True, exist_ok=True)
        empty = self.path.exists() and self.path.stat().st_size == 0
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        try:
            if empty or self.db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("Failed integrity check")
        except sqlite3.DatabaseError as exc:
            self.db.close()
            if getattr(exc, "sqlite_errorcode", None) not in (None, sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
                raise
            self.db = self._recover()
            self.recovered = True
        try:
            self.db.row_factory = sqlite3.Row
            self._setup(fts)
            if self.embedder is not None and not self.recovered:
                # A MiniLM vector and a BGE vector can both have 384 components.
                with self.db:
                    self.db.execute("CREATE TABLE IF NOT EXISTS embedding_model(name TEXT)")
                    row = self.db.execute("SELECT name FROM embedding_model").fetchone()
                    if not row or row[0] != settings.RAG_EMBEDDING_MODEL:
                        self.db.execute("UPDATE chunks SET embedding=NULL WHERE embedding IS NOT NULL")
                        self.db.execute("DELETE FROM embedding_model")
                        self.db.execute("INSERT INTO embedding_model VALUES(?)", (settings.RAG_EMBEDDING_MODEL,))
            if not self.recovered and self.db.execute("SELECT 1 FROM chunks LIMIT 1").fetchone():
                self.backup()
                if self.embedder is not None and self.db.execute("SELECT 1 FROM chunks WHERE embedding IS NULL LIMIT 1").fetchone():
                    self.defer()
        except Exception:
            self.db.close()
            raise

    def close(self):
        self.closed.set()
        with self.lock:
            self.db.close()

    def _recover(self):
        for file in sorted(self.backups.glob("knowledge-????-??-??.db"), reverse=True):
            try:
                with closing(sqlite3.connect(file.as_uri() + "?immutable=1", uri=True)) as src:
                    if valid(src):
                        copy = sqlite3.connect(":memory:", check_same_thread=False)
                        src.backup(copy)
                        logger.warning("Knowledge database corrupt. Recovered read-only backup {}", file.name)
                        return copy
            except sqlite3.DatabaseError:
                continue
        raise ValueError("Knowledge database corrupt. No usable backup. Original preserved.")

    def _setup(self, fts):
        db = self.db
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version not in (0, 1) or (version and not valid(db)):
            raise ValueError("Unsupported knowledge database. No migration applied.")
        if not version and db.execute("SELECT 1 FROM sqlite_master").fetchone():
            raise ValueError("Unrecognized database. Preserved unchanged.")
        if not self.recovered:
            db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA foreign_keys=ON")
        with db:
            if not version:
                db.execute("BEGIN IMMEDIATE")
                db.execute("""CREATE TABLE chunks(
                    id INTEGER PRIMARY KEY, text TEXT NOT NULL, source_path TEXT NOT NULL,
                    source_hash TEXT NOT NULL, chunk_hash TEXT UNIQUE NOT NULL,
                    trust TEXT NOT NULL CHECK(trust IN ('user_stated','imported','web','model_inferred')),
                    status TEXT NOT NULL CHECK(status IN ('verified','assumed','outdated')),
                    supersedes INTEGER REFERENCES chunks(id), flagged INTEGER NOT NULL,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, embedding BLOB)""")
                db.execute("""CREATE TABLE sources(path TEXT, hash TEXT, position INTEGER,
                            chunk INTEGER REFERENCES chunks(id), PRIMARY KEY(path,position))""")
                db.execute("CREATE INDEX by_chunk ON sources(chunk)")
                db.execute(f"PRAGMA application_id={APP_ID}")
                db.execute("PRAGMA user_version=1")
        self.fts = False
        if fts:
            try:
                with db:
                    db.execute("BEGIN")
                    db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS search_index USING fts5(text)")
                    db.execute("""INSERT INTO search_index(rowid,text) SELECT id,text FROM chunks
                                WHERE id NOT IN (SELECT rowid FROM search_index)""")
                self.fts = True
            except sqlite3.OperationalError as exc:
                if "fts5" not in str(exc).lower():
                    raise
        if not self.fts:
            logger.warning("Knowledge keyword search using LIKE fallback")
        if self.recovered:
            db.execute("PRAGMA query_only=ON")

    def backup(self):
        with self.lock:
            if self.recovered:
                return
            self.backups.mkdir(exist_ok=True)
            target = self.backups / f"knowledge-{date.today().isoformat()}.db"
            if target.exists():
                return
            with tempfile.NamedTemporaryFile(dir=self.backups, delete=False) as stream:
                tmp = Path(stream.name)
            try:
                with closing(sqlite3.connect(tmp)) as dest:
                    self.db.backup(dest)
                    if not valid(dest):
                        raise ValueError("Invalid knowledge snapshot")
                if not target.exists():
                    os.rename(tmp, target)
            finally:
                tmp.unlink(missing_ok=True)
            owned = []
            for path in sorted(self.backups.glob("knowledge-????-??-??.db"), reverse=True):
                try:
                    date.fromisoformat(path.stem[10:])
                    if path.is_symlink():
                        continue
                    with closing(sqlite3.connect(path.as_uri() + "?immutable=1", uri=True)) as src:
                        if valid(src):
                            owned.append(path)
                except (ValueError, sqlite3.Error):
                    continue
            for path in owned[7:]:
                path.unlink()

    def defer(self):
        if self.worker is None:
            self.worker = threading.Thread(target=self.backfill, daemon=True, name="knowledge-backfill")
            self.worker.start()

    def backfill(self):
        try:
            while not self.closed.is_set():
                if not monitor.can_run_background():
                    self.closed.wait(1)
                    continue
                with self.lock:
                    if self.closed.is_set():
                        return
                    rows = self.db.execute("SELECT id,text FROM chunks WHERE embedding IS NULL LIMIT 32").fetchall()
                    if not rows:
                        self.worker = None
                        return
                blobs = self.vectors([row[1] for row in rows], deferred=True)
                if not blobs:
                    continue
                if blobs[0] is None:
                    return
                with self.lock:
                    if self.closed.is_set():
                        return
                    with self.db:
                        self.db.executemany("UPDATE chunks SET embedding=? WHERE id=?",
                                            [(blob, row[0]) for blob, row in zip(blobs, rows)])
        except sqlite3.Error:
            logger.warning("Deferred knowledge indexing unavailable")
        finally:
            with self.lock:
                if self.worker is threading.current_thread():
                    self.worker = None

    def vectors(self, texts, *, query=False, deferred=False):
        if self.embedder is None:
            return [None] * len(texts)
        try:
            output = []
            for i in range(0, len(texts), 32):
                if query and monitor.pressure():
                    return [None]
                if not query and not monitor.can_run_background():
                    if deferred:
                        return []
                    self.defer()
                    return output + [None] * (len(texts)-i)
                batch = texts[i:i+32]
                if query:
                    batch = [QUERY_PREFIX + text for text in batch]
                values = np.asarray(self.embedder(batch), dtype=np.float32)
                if values.ndim != 2 or len(values) != len(batch) or not np.isfinite(values).all():
                    raise ValueError("Invalid embeddings")
                output.extend(v.tobytes() for v in values)
            return output
        except BlockingIOError:
            if deferred:
                self.closed.wait(0.5)
                return []
            if not query:
                self.defer()
            return [None] * len(texts)
        except Exception:
            logger.warning("Knowledge embedding unavailable. Using keywords.")
            return [None] * len(texts)

    def ingest(self, path, file_hash, text):
        if self.recovered:
            raise ValueError("Recovered knowledge is read-only")
        path = str(path)
        db = self.db
        with self.lock, db:
            previous = db.execute("SELECT hash,chunk FROM sources WHERE path=? ORDER BY position", (path,)).fetchall()
            if previous and previous[0]["hash"] == file_hash:
                return 0
            parts = [(i, text[i:i+800]) for i in range(0, len(text), 800) if text[i:i+800].strip()]
            hashes = [digest(chunk.encode()) for _, chunk in parts]
            known = {h: row[0] for h in set(hashes) if
                     (row := db.execute("SELECT id FROM chunks WHERE chunk_hash=?", (h,)).fetchone())}
            new = {h: chunk for h, (_, chunk) in zip(hashes, parts) if h not in known}
            vectors = dict(zip(new, self.vectors(list(new.values()))))
            db.execute("DELETE FROM sources WHERE path=?", (path,))
            stamp = now()
            previous_ids = {r["chunk"] for r in previous}
            for pos, (h, (offset, chunk)) in enumerate(zip(hashes, parts)):
                flagged = int(bool(INSTRUCTION.search(text[max(0, offset-64):offset+864])))
                if h not in known:
                    old = previous[pos]["chunk"] if pos < len(previous) else None
                    cur = db.execute("""INSERT INTO chunks(text,source_path,source_hash,chunk_hash,trust,status,
                                     supersedes,flagged,created_at,updated_at,embedding)
                                     VALUES(?,?,?,?,'imported','assumed',?,?,?,?,?)""",
                                     (chunk, path, file_hash, h, old, flagged, stamp, stamp, vectors[h]))
                    known[h] = cur.lastrowid
                    if self.fts:
                        db.execute("INSERT INTO search_index(rowid,text) VALUES(?,?)", (cur.lastrowid, chunk))
                else:
                    # A reintroduced chunk with no other live source is current again.
                    if known[h] not in previous_ids:
                        db.execute("""UPDATE chunks SET status='assumed', source_path=?, source_hash=?
                                   WHERE id=? AND status='outdated'
                                   AND NOT EXISTS (SELECT 1 FROM sources WHERE chunk=?)""",
                                   (path, file_hash, known[h], known[h]))
                    db.execute("""UPDATE chunks SET flagged=max(flagged,?), updated_at=?,
                                source_hash=CASE WHEN source_path=? THEN ? ELSE source_hash END WHERE id=?""",
                               (flagged, stamp, path, file_hash, known[h]))
                db.execute("INSERT INTO sources VALUES(?,?,?,?)", (path, file_hash, pos, known[h]))
            for old in previous:
                ref = db.execute("SELECT path,hash FROM sources WHERE chunk=? LIMIT 1", (old["chunk"],)).fetchone()
                if not ref:
                    db.execute("UPDATE chunks SET status='outdated',updated_at=? WHERE id=?", (stamp, old["chunk"]))
                else:
                    db.execute("UPDATE chunks SET source_path=?,source_hash=? WHERE id=? AND source_path=?",
                               (ref[0], ref[1], old["chunk"], path))
            return len(new)

    def update(self, id, status, supersedes=None):
        if self.recovered or status not in ("outdated", "verified") or type(id) is not int:
            raise ValueError("Expected a writable record ID and verified or outdated status")
        with self.lock, self.db:
            stamp = now()
            if supersedes is not None:
                if type(supersedes) is not int or status != "verified":
                    raise ValueError("A verified replacement and old ID are required")
                seen = {id}
                cursor = supersedes
                while cursor is not None:
                    if cursor in seen:
                        raise ValueError("Supersession cycle")
                    seen.add(cursor)
                    row = self.db.execute("SELECT supersedes FROM chunks WHERE id=?", (cursor,)).fetchone()
                    if not row:
                        raise ValueError("Unknown old ID")
                    cursor = row[0]
                self.db.execute("UPDATE chunks SET status='outdated',updated_at=? WHERE id=?", (stamp, supersedes))
            if not self.db.execute("""UPDATE chunks SET status=?,updated_at=?,supersedes=coalesce(?,supersedes)
                                    WHERE id=?""", (status, stamp, supersedes, id)).rowcount:
                raise ValueError("Unknown knowledge ID")
        self.backup()

    def search(self, query):
        words = list(dict.fromkeys(re.findall(r"[^\W_]+", query.casefold())))[:16]
        if not words:
            return []
        # Embedding runs outside the store lock so concurrent writes are not blocked.
        blob = self.vectors([query], query=True)[0]
        with self.lock:
            if self.fts:
                expr = " OR ".join(f'"{w}"' for w in words)
                hits = self.db.execute("""SELECT rowid FROM search_index WHERE search_index MATCH ?
                                        ORDER BY bm25(search_index),rowid LIMIT 80""", (expr,))
            else:
                cond = " OR ".join("text LIKE ?" for _ in words)
                hits = self.db.execute("SELECT id FROM chunks WHERE " + cond + " ORDER BY id LIMIT 80",
                                       [f"%{w}%" for w in words])
            scores = {r[0]: 1/(1+i) for i, r in enumerate(hits)}
            if blob:
                q = np.frombuffer(blob, dtype=np.float32)
                # Rerank only the keyword candidates; a full-table vector scan is
                # reserved for truly semantic-only queries with no keyword match.
                keys = list(scores)
                if keys:
                    marks = ",".join("?" * len(keys))
                    candidates = self.db.execute(
                        f"SELECT id,embedding FROM chunks WHERE embedding IS NOT NULL AND id IN ({marks})",
                        keys)
                else:
                    candidates = self.db.execute(
                        "SELECT id,embedding FROM chunks WHERE embedding IS NOT NULL")
                for key, data in candidates:
                    v = np.frombuffer(data, dtype=np.float32)
                    if v.shape == q.shape:
                        similarity = float(q @ v / max(float(np.linalg.norm(q)*np.linalg.norm(v)), 1e-9))
                        if similarity >= 0.4:
                            scores[key] = scores.get(key, 0) + similarity * 0.6
            preferences = retention(self.root)
            excluded = set()
            if preferences.get("auto"):
                excluded = {r[0] for r in self.db.execute("""SELECT s.path FROM sources s
                    JOIN chunks c ON c.id=s.chunk GROUP BY s.path
                    HAVING max(c.flagged)=1 OR min(c.status='outdated')=1""")}
                if self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='watched'").fetchone():
                    excluded.update(r[0] for r in self.db.execute("SELECT path FROM watched WHERE active=0"))
            ranked = []
            for key, score in scores.items():
                row = self.db.execute("SELECT * FROM chunks WHERE id=?", (key,)).fetchone()
                if preferences:
                    sources = list(self.db.execute("SELECT path,hash FROM sources WHERE chunk=?", (key,)))
                    sources = sources or [(row["source_path"],row["source_hash"])]
                    visible = [(p,h) for p,h in sources if preferences.get(source_id(p,h),
                               "discard" if preferences.get("auto") and (p in excluded or row["flagged"] or row["status"]=="outdated") else "keep")!="discard"]
                    if not visible:
                        continue
                    if not any(p==row["source_path"] for p,h in visible):
                        row = dict(row,source_path=visible[0][0])
                start = min((row["text"].lower().find(w) for w in words if w in row["text"].lower()), default=0)
                start = max(0, start-100)
                item = {k: row[k] for k in ("id", "source_path", "status", "trust", "supersedes")}
                item.update(text=row["text"][start:start+400], flagged=bool(row["flagged"]), untrusted=True)
                ranked.append((row["status"] == "outdated", -score, key, item))
            return [entry[-1] for entry in sorted(ranked)[:4]]
