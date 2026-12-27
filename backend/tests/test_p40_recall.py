from core.config import settings
from memory.long_term import LongTermMemory


def test_recall_prefers_distinctive_words_after_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "MEMORY_DIR", tmp_path)
    store = LongTermMemory(offline=True)
    for note in ("My cat is Zoe", "My dog’s name is Rex", "My editor is Vim",
                 "I use a mouse", "I use a stylus"):
        store.add(note)
    reopened = LongTermMemory(offline=True)
    assert reopened.search("What's my cat called?", 1)[0]["content"] == "My cat is Zoe"
    assert reopened.search("Which editor do I use?", 1)[0]["content"] == "My editor is Vim"
