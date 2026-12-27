import pytest
from agent.planning import preserve_literals, simple_action


@pytest.mark.parametrize("text, expected", [
    ("Rename alpha.txt to beta.txt", "move_path"),
    ("Move item.md onto b.md replacing it", "move_path"),
    ("List my tasks", "list_tasks"),
    ("Edit q.txt replacing every cat with dog", "edit_file"),
    ("Find a symbol using content search", "search_files"),
])
def test_direct_intent(text, expected):
    assert simple_action(text)[0] == expected


def test_plain_word_has_no_newline():
    request = "Append the word wood to stock.md."
    args = preserve_literals(request, "append_file", dict(content="\nwood", start_line=True))
    assert args == dict(content="wood", start_line=False)
    assert simple_action("Move *.txt to folder") is None
    assert simple_action("List my tasks then delete all") is None


def test_matching_fallback_only():
    assert simple_action("Try moving a to b. On failure move c to b.")[0] == "move_path"
    assert simple_action("Try editing colors. If missing, replace yellow with green.")[0] == "edit_file"
    assert simple_action("Try moving a to b. On failure delete a.") is None
    assert simple_action("Replace black with white in design.md")[0] == "edit_file"


def test_exact_single_literal_preserves_filename():
    request = 'Write exactly v3.2 to "build version.txt".'
    assert simple_action(request)[0] == "write_file"
    assert preserve_literals(request, "write_file", dict(path="x", content="v3.2.")) == dict(path="x", content="v3.2")
    assert simple_action('Write exactly two paragraphs to "a.md".') is None
