"""Atomic JSON memory with a disposable, content-checked semantic index."""
from __future__ import annotations

import json
import hashlib
import os
import re
import tempfile
import sys
from collections import Counter, OrderedDict
from copy import deepcopy
from uuid import uuid4
from contextlib import contextmanager
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
from loguru import logger

from core.config import settings
from rules.store import writer
from .catalog import classify, eligible, metadata as note_meta, revision


QUERY_PREFIX = "Represent this sentence for searching relevant passages: "

_COMMON = set("a an the is are was were do does did how where what who when why which i me my mine to of for in on at and or it you your can could please would tell about remember recall know have has that this with".split())


def _normal(text):
    return " ".join(text.casefold().split())


def _terms(text):
    normalized = re.sub(r"(?<=\w)['’]s\b", "", _normal(text))
    return set(re.findall(r"\w+(?:[-.]\w+)*", normalized)) - _COMMON


@contextmanager
def _atomic(path):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            yield out
            out.flush()
            os.fsync(out.fileno())
            out.close()
            os.replace(tmp, path)
        finally:
            out.close()
            tmp.unlink(missing_ok=True)


class LongTermMemory:
    """
    File-based long-term memory with categories, importance, and optional vector search.
    """

    def __init__(self, *, offline=False):
        self.memory_file = settings.MEMORY_DIR / "long_term.json"
        self.embeddings_file = settings.MEMORY_DIR / "long_term_embeddings.npz"
        self.memories: List[Dict[str, Any]] = []
        self._embeddings: Optional[np.ndarray] = None  # shape (N, dim)
        self._model = None
        self._cache = OrderedDict()
        self._lock = threading.RLock()
        self._rag_enabled = not offline and bool(getattr(settings, "ENABLE_RAG", True))
        self._load_error = False
        self._stamp = self._signature_on_disk()
        self._load()
        if self._rag_enabled:
            self._loader = threading.Thread(target=self._init_embedder, name="memory-onnx", daemon=True)
            self._loader.start()

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------
    def _signature_on_disk(self):
        try:
            info = self.memory_file.stat()
            return (info.st_ino, info.st_mtime_ns, info.st_size)
        except FileNotFoundError:
            return None

    def _refresh(self):
        stamp = self._signature_on_disk()
        if stamp != self._stamp and stamp is not None and not self._load_error:
            self._cache.clear()
            self._stamp = stamp
            self._embeddings = None
            self._load()

    def mark_for_review(self, note_id):
        with self._lock:
            self._refresh()
            rows = deepcopy(self.memories)
            for note in rows:
                if note.get("id") == note_id:
                    note["metadata"] = dict(note.get("metadata") or {}, needs_review=True)
                    self._commit(rows)
                    return
            raise ValueError("Unknown memory ID")

    def _load(self) -> None:
        if not self.memory_file.exists():
            return
        try:
            items = json.loads(self.memory_file.read_text(encoding="utf-8-sig"))
            if not isinstance(items, list) or any(
                not isinstance(m, dict) or not isinstance(m.get("content"), str)
                or not isinstance(m.get("category", ""), str)
                or not isinstance(m.get("importance", 5), (int, float)) for m in items
            ):
                raise ValueError("Invalid memory format")
            self.memories = items
        except (OSError, ValueError):
            logger.error("Memory unreadable. Writes disabled to preserve existing notes.")
            self._load_error = True
            return
        if self._rag_enabled and self.memories and self.embeddings_file.exists():
            try:
                with np.load(self.embeddings_file, allow_pickle=False) as cache:
                    vectors = cache["vectors"]
                    if (cache["signature"].item() == self._signature()
                            and vectors.shape == (len(items), 384)
                            and np.isfinite(vectors).all()):
                        self._embeddings = vectors
            except Exception:
                logger.warning("Ignoring unreadable memory index")

    def _signature(self):
        inputs = ["fastembed-v1", settings.RAG_EMBEDDING_MODEL, [m["content"] for m in self.memories]]
        return hashlib.sha256(json.dumps(inputs).encode()).hexdigest()

    def _save_index(self):
        if self._embeddings is None:
            return
        try:
            with _atomic(self.embeddings_file) as out:
                np.savez(out, vectors=self._embeddings, signature=self._signature())
        except Exception:
            logger.warning("Index cache unavailable. JSON memory is unaffected.")

    def _commit(self, items):
        if self._load_error:
            raise RuntimeError("Memory file unreadable. Existing notes were preserved.")
        with writer(self.memory_file.parent):
            if self._signature_on_disk() != self._stamp:
                raise RuntimeError("Memory changed externally. Review again.")
            with _atomic(self.memory_file) as out:
                out.write(json.dumps(items, ensure_ascii=False, indent=2, allow_nan=False).encode())
            self._stamp = self._signature_on_disk()
            self.memories = items
            self._cache.clear()

    def _init_embedder(self) -> None:
        try:
            from fastembed import TextEmbedding

            cache = os.getenv("FASTEMBED_CACHE_PATH")
            if not cache and sys.prefix != sys.base_prefix:
                cache = str(Path(sys.prefix) / "bge")
            model = TextEmbedding(settings.RAG_EMBEDDING_MODEL, threads=2,
                                  providers=["CPUExecutionProvider"], cache_dir=cache,
                                  local_files_only=os.getenv("HF_HUB_OFFLINE") == "1")
            # Never hold the search lock during model download or initial encoding.
            while True:
                with self._lock:
                    self._refresh()
                    stamp = self._stamp
                    texts = [row["content"] for row in self.memories]
                    vectors = self._embeddings
                rebuild = bool(texts) and vectors is None
                if rebuild:
                    vectors = self._encode(model, texts)
                with self._lock:
                    if self._stamp != stamp:
                        continue
                    self._model = model
                    self._embeddings = vectors
                    self._cache.clear()
                    if rebuild:
                        self._save_index()
                    break
        except Exception as exc:
            logger.warning("FastEmbed unavailable, using keyword recall: {}", exc)
            self._rag_enabled = False

    @staticmethod
    def _encode(model, texts):
        if not texts:
            return np.empty((0, 384), dtype=np.float32)
        vectors = np.asarray(list(model.embed(texts, batch_size=32)), dtype=np.float32)
        if vectors.shape != (len(texts), 384) or not np.isfinite(vectors).all():
            raise ValueError("Invalid BGE vectors")
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        if not norms.all():
            raise ValueError("Empty BGE vector")
        return vectors / norms

    def _embed(self, texts: List[str]) -> np.ndarray:
        if self._model is None:
            if self._rag_enabled:
                raise BlockingIOError("Embedder loading")
            raise RuntimeError("Embedder not available")
        return self._encode(self._model, texts)

    def _rebuild_embeddings(self) -> None:
        self._cache.clear()
        if not self.memories or self._model is None:
            self._embeddings = None
            return
        texts = [m.get("content", "") for m in self.memories]
        logger.info(f"Building embeddings for {len(texts)} memories…")
        self._embeddings = self._embed(texts)
        self._save_index()

    def add(self, content: str, category: str = "general", importance: int = 5,
            metadata: Optional[Dict] = None) -> bool:
        """Return False when the same note already exists in this category."""
        content = content.strip()
        category = category.strip() or "general"
        if not content:
            raise ValueError("Memory cannot be blank")
        with self._lock:
            self._refresh()
            key = (_normal(category), _normal(content))
            for i, note in enumerate(self.memories):
                if (_normal(note.get("category", "general")), _normal(note["content"])) == key:
                    if not note_meta(note).get("archived") and importance > note.get("importance", 5):
                        items = self.memories.copy()
                        items[i] = dict(note, importance=min(10, importance))
                        self._commit(items)
                    return False
            entry = {
                "id": "mem_" + uuid4().hex, "content": content, "category": category,
                "importance": max(1, min(10, importance)),
                "created_at": datetime.now().isoformat(), "metadata": deepcopy(metadata or {}),
            }
            self._commit(self.memories + [entry])
            if self._rag_enabled and self._model is not None:
                try:
                    if self._embeddings is None:
                        self._rebuild_embeddings()
                    else:
                        self._embeddings = np.vstack([self._embeddings, self._embed([content])])
                        self._save_index()
                except Exception:
                    self._embeddings = None
                    logger.warning("Index update failed. Keyword recall remains available.")
            return True

    def change(self, version, action, content="", category=""):
        """Optimistic edit. The revision includes metadata as well as the text."""
        with self._lock:
            self._refresh()
            rows = deepcopy(self.memories)
            matches = [r for r in rows if revision(r) == version]
            if len(matches) != 1:
                raise ValueError("Memory changed or ambiguous. Refresh before editing.")
            note = matches[0]
            if not isinstance(note.get("metadata", {}), dict):
                raise ValueError("Unsupported metadata. Note preserved.")
            meta = note.setdefault("metadata", {})
            changed_text = False
            if action == "edit":
                if any(r is not note and not note_meta(r).get("archived")
                       and _normal(r["content"]) == _normal(content)
                       and _normal(r.get("category", "general")) == _normal(category) for r in rows):
                    raise ValueError("Already saved in this category.")
                if not content.strip() or not category.strip():
                    raise ValueError("Memory and category are required.")
                changed_text = content != note["content"]
                note.update(content=content, category=category)
                meta.update(needs_review=False, reply_style=category == "reply_style")
            elif action in ("archive", "restore"):
                meta["archived"] = action == "archive"
            elif action == "verify":
                meta["needs_review"] = False
            else:
                raise ValueError("Unknown memory action.")
            meta["updated_at"] = datetime.now().astimezone().isoformat()
            if action in ("verify", "edit"):
                meta["checked_at"] = meta["updated_at"]
            self._commit(rows)
            if changed_text and self._embeddings is not None:
                if self._model is not None:
                    try:
                        self._embeddings[rows.index(note)] = self._embed([content])[0]
                        self._save_index()
                    except Exception:
                        self._embeddings = None
                        logger.warning("Edited note saved. Using keyword recall.")
                else:
                    self._embeddings = None

    def _flags(self):
        # Must hold _lock. Reclassify on write, external refresh or date rollover.
        key = self._stamp, datetime.now().date()
        if getattr(self, "_flags_key", None) != key:
            self._flags_cache = classify(self.memories)
            self._flags_key = key
        return self._flags_cache

    def available(self, category=None):
        rows = self.get_all()
        return [r for r, flags in zip(rows, classify(rows))
                if eligible(flags) and (not category or r.get("category") == category)]

    def search(self, query: str, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        limit = settings.RAG_TOP_K if limit is None else limit
        terms = _terms(query)
        if not terms or limit <= 0:
            return []
        with self._lock:
            self._refresh()
            # Include the live query vector so a failed encoder cannot reuse semantic hits.
            vector = None
            if self._rag_enabled and self._model is not None and self._embeddings is not None:
                try:
                    vector = self._embed([QUERY_PREFIX + query])[0]
                except Exception:
                    logger.warning("Semantic retrieval failed. Using keyword recall.")
            cache_key = (_normal(query), limit, None if vector is None else vector.tobytes())
            if cache_key in self._cache:
                self._cache.move_to_end(cache_key)
                return deepcopy(self._cache[cache_key])
            scores = None
            if vector is not None:
                try:
                    scores = self._embeddings @ vector
                except (ValueError, TypeError):
                    logger.warning("Semantic index mismatch. Using keyword recall.")
            ranked = []
            frequency = Counter()
            flags = self._flags()
            for i, note in enumerate(self.memories):
                if not eligible(flags[i]):
                    continue
                text = _normal(note["content"])
                hits = terms & _terms(text)
                sim = float(scores[i]) if scores is not None else 0.0
                semantic = sim if np.isfinite(sim) and sim >= settings.RAG_MIN_SCORE else 0.0
                if not hits and not semantic:
                    continue
                exact = bool(hits) and _normal(query) in text
                score = (len(hits) / len(terms) + 0.7 * semantic + 0.5 * exact
                         + 0.005 * note.get("importance", 5))
                frequency.update(hits)
                ranked.append((score, i, hits))
            results, seen = [], set()
            def relevance(row):
                score, index, matches = row
                # Break ties using distinctive query words, then original recency.
                return score, sum(1 / frequency[word] for word in sorted(matches)), index

            for score, i, _ in sorted(ranked, key=relevance, reverse=True):
                note = self.memories[i]
                key = _normal(note["content"])
                if key in seen:
                    continue
                seen.add(key)
                reason = "Exact phrase" if _normal(query) in key else (
                    "Shared words" if terms & _terms(key) else "Semantic match")
                results.append(dict(deepcopy(note), _score=round(score, 4), _reason=reason))
                if len(results) >= limit:
                    break
            self._cache[cache_key] = deepcopy(results)
            if len(self._cache) > 32:
                self._cache.popitem(last=False)
            return results

    def context_notes(self, query, limit):
        with self._lock:
            self._refresh()
            hits = self.search(query, limit)
            if limit <= 0:
                return []
            for note, flags in zip(self.memories, self._flags()):
                if note_meta(note).get("reply_style") and eligible(flags):
                    style = dict(deepcopy(note), _reason="Reply style")
                    return ([style] + [h for h in hits if h["content"] != note["content"]])[:limit]
            return hits

    def get_all(self, category: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            self._refresh()
            return deepcopy([m for m in self.memories if not category or m.get("category") == category])

    def count(self) -> int:
        with self._lock:
            self._refresh()
            return len(self.memories)

    def get_projects(self) -> List[Dict[str, Any]]:
        return self.get_all(category="project")

    def clear(self) -> None:
        with self._lock:
            self._commit([])
            self._embeddings = None
            self.embeddings_file.unlink(missing_ok=True)
            self.embeddings_file.with_suffix(".npy").unlink(missing_ok=True)

    def rebuild_index(self) -> str:
        with self._lock:
            if self._model is None:
                return "RAG not available (FastEmbed loading or unavailable)"
            self._rebuild_embeddings()
            return f"Rebuilt embeddings for {len(self.memories)} memories"
