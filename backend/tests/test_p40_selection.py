from agent import tool_selection
import pytest


def test_budget_preserves_priority_and_unicode(monkeypatch):
    tools = [{"function": {"name": str(i), "description": "é"*6500}} for i in range(3)]
    monkeypatch.setattr(tool_selection.tokens, "context_chars", lambda *args: 50000)
    monkeypatch.setattr(tool_selection.planning, "route", lambda *args: tools[::-1])
    assert tool_selection.choose_tools(None, tools, [{}, {}], "", False) == [tools[-1]]


@pytest.mark.asyncio
async def test_duplicate_notes_do_not_fill_prompt(brain, monkeypatch):
    from core.config import settings
    monkeypatch.setattr(settings, "ENABLE_LONG_TERM_MEMORY", True)
    class Memory:
        def count(self):
            return 2

        def search(self, *args, **kwargs):
            return [{"content": "same fact"}] * 2
    monkeypatch.setattr(brain, "long_memory", Memory())
    _, used = await brain._build_messages("recall")
    assert len(used) == 1
