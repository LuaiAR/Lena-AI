import json

from evals.live import HERE, check


def test_append_scoring(tmp_path):
    cases = json.loads((HERE / "live_cases/tool_shapes.json").read_bytes())
    case = next(c for c in cases if c["tool"] == "append_file")
    calls = [("append_file", "success", "")]
    path = tmp_path / "tags.txt"
    path.write_bytes(b"red redalpha\nbeta")
    assert not check(case, tmp_path, calls, None)
    path.write_bytes(b"red red\nalpha\nbeta")
    assert check(case, tmp_path, calls, None)
    assert not check(case, tmp_path, [], None)
