import json
import os
import sys
import time
from pathlib import Path
from unittest.mock import patch

import psutil
import pytest
from core.config import settings
from skills import processes, web_search
from skills.desktop import DesktopSkill, pyautogui
from skills.files import FilesSkill
from skills.policy import decide
from skills.registry import _argument_error
from skills.tasks_skill import TasksSkill
from tasks.store import TaskStore


def test_files(tmp_path):
    run = FilesSkill()._execute
    p = tmp_path / "demo.py"
    p.write_text("x\n" * 4999 + "last", encoding="utf8")
    page = run("read_file", dict(path=p, offset_line=4999, limit_lines=1)).data
    assert page["total_lines"] == 5000 and page["truncated"] and page["content"] == "4999: x\n"
    assert len(run("read_file", dict(path=p, max_chars=9)).data["content"]) == 9
    for name in [".env", "test.bin"]:
        (tmp_path/name).write_bytes(b"last" + (b"\0" if name.endswith("bin") else b""))
    sub = tmp_path / "dist"
    sub.mkdir()
    (sub/"x.py").write_bytes(b"last")
    assert len(run("search_files", dict(root=tmp_path, pattern="*")).data["results"]) == 1
    hits = run("search_files", dict(root=tmp_path, pattern="^last", mode="content")).data["results"]
    assert hits == [dict(file=str(p), line=5000, snippet="last")]
    assert len(run("list_directory", dict(path=tmp_path, depth=2, sort="modified")).data["items"]) == 5
    assert run("list_directory", dict(path=tmp_path, max_entries=1)).data["truncated"]
    for old in ["x", "absent"]:
        assert "Candidate lines" in run("edit_file", dict(path=p, old_text=old, new_text="y")).message
    data = run("edit_file", dict(path=p, old_text="last", new_text="end")).data
    assert Path(data["backup_path"]).exists() and "+end" in data["diff"]
    run("append_file", dict(path=p, content="!"))
    assert p.read_bytes().endswith(b"end!")
    run("append_file", dict(path=p, content="?", old_text="end", new_text="wrong"))
    assert p.read_bytes().endswith(b"end!?")
    assert run("write_file", dict(path=p, content="abc")).data["overwrote"]


def test_runner():
    data = processes.run("run_python", dict(code="import sys; print(sys.argv[1]+'x'*6200+'終')", args=["🙂"])).data
    assert data["stdout"].startswith("🙂") and data["stdout"].endswith("終\n")
    assert data["truncated"] and len(data["stdout"]) == 6000
    assert not processes.run("run_python", dict(code="input()", timeout=3)).data["timed_out"]
    assert "test" in processes.run("run_shell", dict(command="echo test")).data["stdout"]
    assert "+00:00" in processes.execute("get_datetime", dict(tz="UTC")).message


def test_timeout_tree():
    code = """import subprocess,sys,time
p = subprocess.Popen([sys.executable, '-c', 'import time;time.sleep(30)'])
print(p.pid, flush=True)
time.sleep(30)
"""
    result = processes.run("run_python", dict(code=code, timeout=2))
    assert result.data["timed_out"]
    pid = int(result.data["stdout"])
    # A terminated Windows child can disappear between lookup and status.
    try:
        child = psutil.Process(pid)
        child.wait(timeout=2)
    except psutil.NoSuchProcess:
        return
    except psutil.TimeoutExpired:
        pytest.fail(f"Timed-out command left a running child: {pid}")


def test_background():
    cmd = "echo ready; " + ("Start-Sleep 20" if os.name == "nt" else "sleep 20")
    args = dict(name="test", command=cmd)
    pid = processes.execute("start_process", args).data["pid"]
    try:
        assert processes.owned(pid)
        for _ in range(50):
            if "ready" in processes.execute("read_process", args).data["stdout"]:
                break
            time.sleep(.1)
        else:
            pytest.fail("Missing background output")
    finally:
        processes.execute("stop_process", args)
    assert not processes.owned(pid)


def test_task_links(tmp_path):
    run = TasksSkill(TaskStore(tmp_path))._execute
    for _ in range(4):
        error = run("create_task", dict(title="Report", parent_id="Project Alpha", depends_on=[]))
        assert error.message == "Unknown parent ID" and "list_tasks" in error.data["hint"]
    parent = run("create_task", dict(title="Report")).data["id"]
    assert run("create_task", dict(title="Draft", parent_id=f" {parent} ")).data["parent_id"] == parent


def test_web():
    skill = web_search.WebSearchSkill()
    with patch.object(web_search, "DDGS") as ddgs:
        ddgs.return_value.__enter__.return_value.text.return_value = [{"title": "hit"}]
        for _ in range(2):
            assert skill._search_web("query").data["results"][0]["title"] == "hit"
        assert ddgs.call_count == 1
    with pytest.raises(ValueError):
        skill._fetch_webpage("file:///example")
    with patch.object(web_search.httpx, "Client") as client:
        client.return_value.__enter__.return_value.get.return_value.text = "<script>x</script>" + "a"*13000
        assert skill._fetch_webpage("https://example.org", 20000).data["content"] == "a"*12000


def test_policy_and_validation():
    assert pyautogui.FAILSAFE is True
    for spec in DesktopSkill().get_tools():
        assert decide(None, spec["function"]["name"], {}, {}).action == "allow"
    class Custom:
        def get_tools(self):
            return FilesSkill().get_tools()
    assert _argument_error(Custom(), "read_file", {"path": 3})
    assert decide(None, "start_process", {"command":"rd /s /q X"}, {}).action == "confirm"


@pytest.mark.asyncio
async def test_coding_turn(brain, fake_llama, tmp_path):
    assert brain.schema_tokens <= settings.TOOL_SCHEMA_BUDGET_TOKENS
    from agent.orchestrator import skill_registry
    discovered = await skill_registry.execute_tool("discover_tools", {"group": "rules"})
    assert "list_rules" in {t["function"]["name"] for t in discovered.data}
    p = tmp_path/"demo.py"
    p.write_bytes(b"def demo():\n    return 1\nimport unittest\nclass TestDemo(unittest.TestCase):\n    def test_result(self): self.assertEqual(demo(), 2)\n")
    calls = [
        ("search_files", dict(root=str(tmp_path), mode="content", pattern="def demo")),
        ("edit_file", dict(path=str(p), old_text="return 1", new_text="return 2")),
        ("run_shell", dict(command=f'"{sys.executable}" -m unittest demo', cwd=str(tmp_path),
                           shell="cmd" if os.name == "nt" else "bash")),
        ("read_file", dict(path=str(p))),
    ]
    for i, (name, args) in enumerate(calls):
        fake_llama.script.append({"tool_calls":[{"type":"function", "id":str(i),
            "function":{"name":name,"arguments":json.dumps(args)}}]})
    fake_llama.script.append("Verified.")
    with patch("skills.registry.approve", return_value=True) as approval:
        answer = await brain.process("Find function demo, edit it to return 2, run the test and read it back")
        approval.assert_awaited_once()
        assert approval.await_args.args[1] == "run_shell"
    assert "Verified." in answer
    results = [m["content"] for m in fake_llama.requests[-1]["messages"] if m["role"] == "tool"]
    assert len(results) == 4 and "diff" in results[1] and "Exit code 0" in results[2]
    assert "return 2" in results[3]
