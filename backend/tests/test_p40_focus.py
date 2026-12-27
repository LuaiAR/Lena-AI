import pytest
from agent.planning import simple_action


@pytest.mark.parametrize("request_text", [
    "Create a task titled Do this and then run it",
    "Can you create a task called foo?",
    "Do not create a task named X",
    "Create a task named X. Delete Y",
    "Append x to y; run z",
])
def test_ambiguous_requests_keep_full_selection(request_text):
    assert simple_action(request_text) is None


def test_action_hints():
    assert simple_action("Please create a task titled Don't panic 🚀.")[0] == "create_task"
    assert simple_action("Append a line to notes.txt")[0] == "append_file"
