import pytest
from agent.planning import preserve_literals, simple_action
from skills import file_tools


def test_literal_title():
    request = 'Create a task named "Send 📨.".'
    assert preserve_literals(request, "create_task", {"title":"Send"})["title"] == "Send 📨."
    assert preserve_literals(request, "create_task", {"title":"other"})["title"] == "other"
    assert simple_action("Append a note to my task") is None


@pytest.mark.parametrize("old,content,expected", [
    ("a", "b", "a\nb"), ("a\n", "b", "a\nb"), ("a", "\nb", "a\nb"),
    ("", "b", "b"), ("a\r\nb", "c", "a\r\nb\r\nc"),
])
def test_line_boundary(tmp_path, old, content, expected):
    path = tmp_path / "log.txt"
    path.write_bytes(old.encode())
    args = preserve_literals("Append a line to log.txt", "append_file", dict(content=content))
    file_tools.change(path, **args)
    assert path.read_bytes() == expected.encode()


def test_word_list_is_data_but_second_action_is_not():
    assert simple_action("Append two lines to list.txt: word red, then word green.")[0] == "append_file"
    assert simple_action("Append two lines to list.txt: red, then delete list.txt") is None
