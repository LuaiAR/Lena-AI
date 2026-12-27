import asyncio
import hashlib
import json
import sqlite3
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

import numpy as np
import pytest

from core import turns_db
from core.config import settings
from knowledge.store import KnowledgeStore
from memory.long_term import LongTermMemory, QUERY_PREFIX
from resources.monitor import monitor


def test_background_index(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "MEMORY_DIR", tmp_path)
    monkeypatch.setattr(settings, "ENABLE_RAG", True)
    path = tmp_path / "long_term.json"
    path.write_text(json.dumps([{"content":"blue bicycle"}]), encoding="utf8")
    before = hashlib.sha256(path.read_bytes()).digest()
    index = tmp_path / "long_term_embeddings.npz"
    np.savez(index, signature="old", vectors=np.zeros((1,384)))
    module = Mock()
    ready = threading.Event()
    def encode(texts, **kwargs):
        assert ready.wait(5)
        return np.ones((len(texts), 384))
    model = module.TextEmbedding.return_value
    model.embed.side_effect = encode
    with patch.dict(sys.modules, fastembed=module):
        memory = LongTermMemory()
        assert memory.search("bicycle")[0]["content"] == "blue bicycle"
        assert memory._model is None
        ready.set()
        memory._loader.join(5)
    assert module.TextEmbedding.call_args.kwargs["providers"] == ["CPUExecutionProvider"]
    assert memory._embeddings.shape == (1,384)
    assert memory._embeddings.dtype == np.float32
    assert np.isclose(np.linalg.norm(memory._embeddings), 1)
    memory.search("bike")
    assert model.embed.call_args.args[0] == [QUERY_PREFIX + "bike"]
    with np.load(index) as cache:
        assert cache["signature"].item() == memory._signature()
        monkeypatch.setattr(settings, "RAG_EMBEDDING_MODEL", "different")
        assert cache["signature"].item() != memory._signature()
    assert hashlib.sha256(path.read_bytes()).digest() == before


def test_knowledge_reindex(tmp_path):
    store = KnowledgeStore(tmp_path)
    store.ingest("doc", "v1", "green room")
    with store.db:
        store.db.execute("UPDATE chunks SET embedding=?", (b"legacy",))
    store.close()
    with patch.object(monitor, "can_run_background", return_value=True), \
         patch.object(monitor, "pressure", return_value=False):
        embed = Mock(side_effect=lambda batch: np.ones((len(batch),384)))
        store = KnowledgeStore(tmp_path, embed)
        if store.worker:
            store.worker.join(5)
        assert store.search("green")
        assert embed.call_args.args[0] == [QUERY_PREFIX + "green"]
        assert store.db.execute("SELECT length(embedding) FROM chunks").fetchone()[0] == 1536
        store.close()


@pytest.mark.asyncio
async def test_sixty_messages(brain, fake_llama):
    memory = brain.short_memory
    summary = brain.summarizer
    assert memory.max_messages == 40
    with patch.object(monitor, "busy", return_value=True) as busy:
        memory.add("user", "We chose cobalt for the entrance.")
        memory.add("assistant", "password is confidential")
        memory.add("user", "PIN 4321")
        for i in range(3, 40):
            memory.add("user" if i%2 == 0 else "assistant", f"line {i}")
        assert not summary.pending and summary.task is None
        for i in range(40, 60):
            memory.add("user" if i%2 == 0 else "assistant", f"line {i}")
        await asyncio.sleep(.25)
        assert not fake_llama.requests and len(summary.pending) == 18
        fake_llama.script.extend(["Cobalt entrance.", "Cobalt entrance. Work pending."])
        busy.return_value = False
        await asyncio.wait_for(summary.task, 5)
        assert len(fake_llama.requests) == 2
        assert "cobalt" in str(fake_llama.requests[0])
        assert "Cobalt entrance." in str(fake_llama.requests[1])
        assert "confidential" not in str(fake_llama.requests) and "4321" not in str(fake_llama.requests)
        assert all(not r["chat_template_kwargs"]["enable_thinking"] for r in fake_llama.requests)
        memory.add("user", "What did we decide?")
        busy.return_value = True
        messages, _ = await brain._build_messages("What did we decide?")
        assert "Earlier in this conversation: Cobalt entrance." in messages[-1]["content"]
        assert "Cobalt" not in messages[0]["content"]
        brain.clear_short_memory()
        assert not memory.summary and not summary.pending


def test_history(tmp_path):
    db = turns_db.TurnsDB(tmp_path)
    def add(i):
        db.add_turn("s", str(i), "reply", [{"tool":"read_file","status":"success","data":"hidden"}], {"id":i})
    with ThreadPoolExecutor(8) as workers:
        list(workers.map(add, range(100)))
    db.close()
    db = turns_db.TurnsDB(tmp_path)
    try:
        page = db.history()
        rows = page + db.history(before_id=page[-1]["id"])
        assert [r["id"] for r in rows] == list(range(100, 0, -1))
        assert {int(r["user"]) for r in rows} == set(range(100))
        assert "hidden" not in str(rows)
        with sqlite3.connect(db.path) as conn:
            assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
            assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
        conn.close()
    finally:
        db.close()


@pytest.mark.asyncio
async def test_finished_turn(brain, fake_llama, tmp_path):
    db = turns_db.TurnsDB(tmp_path)
    try:
        with patch.object(turns_db, "add_turn", db.add_turn):
            fake_llama.script.append("Blue.")
            assert await brain.process("Reply with just the word blue.") == "Blue."
        row, = await asyncio.to_thread(db.history)
        assert row["assistant"] == "Blue." and row["session"] == brain.session_id
        assert "turn_end" in row["trace"]["marks"]
    finally:
        db.close()


@pytest.mark.asyncio
async def test_parallel_retrieval(brain):
    barrier = threading.Barrier(2, timeout=3)
    brain.short_memory.add("user", "studio")
    def search(*args, **kwargs):
        barrier.wait()
        return []
    with patch.object(settings, "ENABLE_LONG_TERM_MEMORY", True), \
         patch.object(brain.long_memory, "count", return_value=1), \
         patch.object(brain.long_memory, "search", side_effect=search) as recall, \
         patch.object(brain, "_experience_reference", side_effect=lambda _: search() or ""):
        await brain._build_messages("studio")
        recall.assert_called_once()
    with patch.object(brain.long_memory, "search") as recall:
        await brain._build_messages("studio")
        recall.assert_not_called()
