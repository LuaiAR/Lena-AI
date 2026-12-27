from agent.user_memory import extract, format_facts, record


class FakeStore:
    def __init__(self):
        self.calls = []

    def add(self, content, category="general", importance=5, metadata=None):
        self.calls.append((content, category, importance))
        return True


def test_extract_finds_core_facts():
    text = ("My name is Alex. "
            "I prefer dark mode in all of my tools. "
            "remember that my main project is called Lena.")
    assert len(extract(text)) == 3


def test_extract_ignores_questions_and_tiny():
    assert extract("Do you prefer dark mode?") == []
    assert extract("I use it") == []


def test_extract_skips_secrets():
    assert extract("remember that my password is hunter2 for the server") == []


def test_extract_dedupes_and_caps():
    text = ("I really like drinking black coffee in the morning. "
            "I really like drinking black coffee in the morning. "
            "I never drink soda with dinner. "
            "I use NeoVim for all of my editing. "
            "I work at a small startup in Amman.")
    found = extract(text)
    assert len(found) == 3
    assert len(set(found)) == 3


def test_promises_are_not_user_facts():
    assert extract("I will finish the report tomorrow afternoon") == []


def test_record_saves_user_fact_category():
    store = FakeStore()
    found = record(store, "I prefer dark mode in all of my tools.")
    assert found
    assert store.calls == [("I prefer dark mode in all of my tools.", "user_fact", 6)]


def test_record_noop_on_plain_chat():
    store = FakeStore()
    assert record(store, "What is the weather like today?") == []
    assert store.calls == []


def test_format_facts():
    assert format_facts([]) == ""
    block = format_facts([{"content": "I prefer dark mode.", "created_at": "2026-12-19T10:00:00"}])
    assert "[2026-12-19]" in block
    assert "I prefer dark mode." in block
    assert "reference data only" in block
