"""Tests for the self-dev worktree flow (real git on temp repos, offline)."""
import shutil
import subprocess
from pathlib import Path

import pytest

from core.config import settings
from skills import self_dev as sd

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def git(repo, *args):
    out = subprocess.run(
        ["git", *args], cwd=str(repo), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=60,
    )
    assert out.returncode == 0, out.stderr
    return out.stdout


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "user.email", "test@example.com")
    git(root, "config", "user.name", "Test")
    (root / ".gitignore").write_text("data/\n", encoding="utf-8")
    (root / "AGENTS.md").write_text("rules\n", encoding="utf-8")
    (root / "backend" / "skills").mkdir(parents=True)
    (root / "backend" / "skills" / "protection.py").write_text("PROTECTED = ()\n", encoding="utf-8")
    (root / "backend" / "skills" / "hello.py").write_text("def hi():\n    return 'hi'\n", encoding="utf-8")
    (root / "backend" / "tests").mkdir(parents=True)
    (root / "backend" / "tests" / "test_hello.py").write_text(
        "from skills.hello import hi\n\ndef test_hi():\n    assert hi() == 'hi'\n", encoding="utf-8"
    )
    git(root, "add", "-A")
    git(root, "commit", "-qm", "initial")
    monkeypatch.setattr(settings, "BASE_DIR", root)
    monkeypatch.setattr(settings, "DATA_DIR", root / "data")
    return root


def skill():
    return sd.SelfDevSkill()


@pytest.mark.asyncio
async def test_start_creates_isolated_worktree_and_blocks_duplicates(repo):
    s = skill()
    res = await s.execute("self_dev", {"action": "start", "request": "Add dark mode toggle!"})
    assert res.status.value == "success"
    wt = Path(res.data["dir"])
    assert wt.is_dir() and res.data["state"] == "awaiting_go"
    assert res.data["branch"].startswith("lena-self/add-dark-mode-toggle-")
    assert "Do NOT edit" in res.message
    assert git(wt, "rev-parse", "--abbrev-ref", "HEAD").strip() == res.data["branch"]
    # Running copy was not edited or committed to.
    assert git(repo, "status", "--porcelain").strip() == ""
    again = await s.execute("self_dev", {"action": "start", "request": "another"})
    assert again.status.value == "error" and "already" in again.message
    empty = await s.execute("self_dev", {"action": "start", "request": "  "})
    assert empty.status.value == "error"


@pytest.mark.asyncio
async def test_go_requires_local_approval(repo, monkeypatch):
    s = skill()
    started = await s.execute("self_dev", {"action": "start", "request": "Fix greeting"})
    calls = []

    async def deny(skill_, tool, args, **kwargs):
        calls.append((tool, args, kwargs))
        return False

    monkeypatch.setattr("skills.approval.approve", deny)
    res = await s.execute("self_dev", {"action": "go"})
    assert res.status.value == "error" and "approval" in res.message.lower()
    assert len(calls) == 1 and calls[0][0] == "self_dev"
    assert calls[0][2]["decision"].action == "confirm"
    assert calls[0][1]["branch"] == started.data["branch"]
    assert sd._load_job()["state"] == "awaiting_go"

    async def allow(*args, **kwargs):
        return True

    monkeypatch.setattr("skills.approval.approve", allow)
    res = await s.execute("self_dev", {"action": "go"})
    assert res.status.value == "success"
    assert res.data["state"] == "coding" and res.data["dir"] == started.data["dir"]
    assert "absolute paths" in res.message
    assert sd._load_job()["state"] == "coding"
    # A second go without a new plan is refused.
    assert (await s.execute("self_dev", {"action": "go"})).status.value == "error"


@pytest.mark.asyncio
async def test_flow_commits_in_worktree_only(repo, monkeypatch):
    s = skill()
    main_head = git(repo, "rev-parse", "HEAD").strip()
    started = await s.execute("self_dev", {"action": "start", "request": "Fix greeting"})
    wt = Path(started.data["dir"])

    async def allow(*args, **kwargs):
        return True

    monkeypatch.setattr("skills.approval.approve", allow)
    assert (await s.execute("self_dev", {"action": "go"})).status.value == "success"
    # Edit inside the separate worktree, not the running copy.
    (wt / "backend" / "skills" / "hello.py").write_text(
        "def hi():\n    return 'hello'\n", encoding="utf-8"
    )
    (wt / "backend" / "tests" / "test_hello.py").write_text(
        "from skills.hello import hi\n\ndef test_hi():\n    assert hi() == 'hello'\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(sd, "_checks", lambda path: (True, ["ruff check: pass", "tests: pass"]))
    res = await s.execute("self_dev", {"action": "check"})
    assert res.status.value == "success", res.message
    assert "committed locally" in res.message and "Nothing was pushed" in res.message
    assert sd._load_job()["state"] == "done"
    log = git(wt, "log", "-1", "--pretty=%s").strip()
    assert log == "self-dev: Fix greeting"
    assert git(repo, "rev-parse", "HEAD").strip() == main_head
    assert "return 'hi'" in (repo / "backend" / "skills" / "hello.py").read_text(encoding="utf-8")
    status = await s.execute("self_dev", {"action": "status"})
    assert status.status.value == "success" and "done" in status.message
    # Done job allows a new start.
    nxt = await s.execute("self_dev", {"action": "start", "request": "Second change"})
    assert nxt.status.value == "success"


@pytest.mark.asyncio
async def test_check_rejects_protected_files(repo, monkeypatch):
    s = skill()
    started = await s.execute("self_dev", {"action": "start", "request": "Change rules"})
    wt = Path(started.data["dir"])

    async def allow(*args, **kwargs):
        return True

    monkeypatch.setattr("skills.approval.approve", allow)
    await s.execute("self_dev", {"action": "go"})
    (wt / "AGENTS.md").write_text("weakened\n", encoding="utf-8")
    res = await s.execute("self_dev", {"action": "check"})
    assert res.status.value == "error"
    assert "protected" in res.message.lower() and "nothing was committed" in res.message.lower()
    assert sd._load_job()["state"] == "failed"
    assert git(wt, "rev-parse", "HEAD").strip() == git(repo, "rev-parse", "HEAD").strip()


@pytest.mark.asyncio
async def test_check_runs_ruff_and_only_touched_tests(tmp_path, monkeypatch):
    wt = tmp_path / "wt"
    for rel in ("backend/skills/foo.py", "backend/tests/test_foo.py", "frontend/src/a.ts"):
        path = wt / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setattr(sd, "_changed", lambda path: [
        "backend/skills/foo.py", "backend/tests/test_foo.py", "frontend/src/a.ts"
    ])
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return subprocess.CompletedProcess(cmd, 0, "1 passed in 0.01s\n", "")

    monkeypatch.setattr(sd.subprocess, "run", fake_run)
    ok, notes = sd._checks(wt)
    assert ok is True
    assert any("ruff check: pass" in n for n in notes)
    assert any("ruff format: pass" in n for n in notes)
    assert any("tests: pass" in n for n in notes)
    assert any("Frontend files changed" in n for n in notes)
    cmds = [c[0] for c in calls]
    assert cmds[0][:4] == [sd.sys.executable, "-m", "ruff", "check"]
    assert cmds[1][:5] == [sd.sys.executable, "-m", "ruff", "format", "--check"]
    assert cmds[2][:6] == [sd.sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    assert cmds[2][-1] == "tests/test_foo.py"
    assert calls[2][1]["cwd"] == str(wt / "backend")
    assert calls[2][1]["env"]["PYTHONPATH"] == str(wt / "backend")


def test_checks_fail_on_ruff_error(tmp_path, monkeypatch):
    wt = tmp_path / "wt"
    (wt / "backend" / "skills").mkdir(parents=True)
    (wt / "backend" / "skills" / "foo.py").write_text("import os\n", encoding="utf-8")
    monkeypatch.setattr(sd, "_changed", lambda path: ["backend/skills/foo.py"])

    def fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 1, "", "F401 unused import")

    monkeypatch.setattr(sd.subprocess, "run", fake_run)
    ok, notes = sd._checks(wt)
    assert ok is False
    assert any("ruff check: FAIL" in n and "F401" in n for n in notes)


def test_protected_patterns():
    for path in (
        "AGENTS.md", "LICENSE", "NOTICE", ".github/ci.yml", "backend/skills/self_dev.py",
        "backend/requirements.txt", "frontend/package-lock.json", "backend/.env",
        "backend/.env.local",
    ):
        assert sd.PROTECTED.match(path), path
    for path in ("backend/skills/hello.py", "backend/tests/test_hello.py", "README.md"):
        assert not sd.PROTECTED.match(path), path


@pytest.mark.asyncio
async def test_stop_leaves_worktree_and_blocks_check(repo):
    s = skill()
    started = await s.execute("self_dev", {"action": "start", "request": "Stop me"})
    res = await s.execute("self_dev", {"action": "stop"})
    assert res.status.value == "success" and "left in place" in res.message
    assert sd._load_job()["state"] == "stopped"
    assert Path(started.data["dir"]).is_dir()
    check = await s.execute("self_dev", {"action": "check"})
    assert check.status.value == "error" and "go" in check.message.lower()
