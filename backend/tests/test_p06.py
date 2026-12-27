from unittest.mock import patch

import pytest
from core.config import settings
from skills import approval, journal, protection
from skills.files import FilesSkill
from skills.policy import Decision, decide


@pytest.mark.parametrize(
    "name", "tokenizer.py keyboard.py monkey.txt secret_santa.md".split()
)
def test_names(name):
    assert not protection.sensitive(name)


@pytest.mark.parametrize(
    "name",
    [
        ".env",
        "id_rsa",
        "passwords.txt",
        "Login Data",
        ".aws/config",
        "Cookies",
        "a.kdbx",
    ],
)
def test_credentials(name):
    assert decide(None, "read_file", {"path": name}, {}).action == "confirm"


@pytest.mark.parametrize(
    "tool",
    "read_file list_directory search_web fetch_webpage open_app_or_url clipboard_action take_screenshot press_hotkey mouse_click mouse_move type_text media_or_volume remember recall create_task list_tasks import_knowledge create_directory write_file write_code_file analyze_screen undo_last_change".split(),
)
def test_safe(tool):
    assert decide(None, tool, {}, {}).action == "allow"


@pytest.mark.parametrize(
    "tool",
    "delete_path patch_own_file rollback_file restart_self create_skill trust_custom_skill rollback_skill kill_process".split(),
)
def test_confirm(tool):
    assert decide(None, tool, {}, {}).action == "confirm"


@pytest.mark.parametrize(
    "cmd",
    [
        "rd /s /q X",
        "del *.txt",
        "Remove-Item x",
        "rmtree(x)",
        "format D:",
        "diskpart",
        "mkfs.ext4",
        "dd of=x",
        "shutdown",
        "Restart-Computer",
        "taskkill",
        "Stop-Process",
        "reg delete",
        "git reset --hard",
        "git clean -fd",
        "git push --force",
        "pip uninstall x",
        "winget uninstall x",
        "choco uninstall x",
        "schtasks /delete",
        "net user",
        "cipher /w",
        "echo 1 > .env",
    ],
)
def test_shell(cmd):
    assert decide(None, "run_shell", {"command": cmd}, {}).action == "confirm"


@pytest.mark.parametrize(
    "code",
    [
        "os.remove('x')",
        "Path('x').unlink()",
        "os.system('rm x')",
        "subprocess.run(['git','clean','-f'])",
    ],
)
def test_python(code):
    assert decide(None, "run_python", {"code": code}, {}).action == "confirm"


def test_files(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path / "data")
    path = tmp_path / "old.txt"
    path.write_bytes(b"x" * 1200)
    for size, expected in [(240, "allow"), (239, "confirm")]:
        assert (
            decide(None, "write_file", {"content": "y" * size}, {"path": path}).action
            == expected
        )
    protection.write_with_backup(path, "new")
    protection.trash(path)
    journal.undo(2)
    assert path.read_bytes() == b"x" * 1200
    protection.write_with_backup(path, "new")
    path.write_bytes(b"edited")
    with pytest.raises(ValueError, match="changed"):
        journal.undo()


@pytest.mark.asyncio
async def test_moves(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path / "data")
    src, dst = tmp_path / "a", tmp_path / "b"
    src.mkdir()
    dst.mkdir()
    (src / "a.TXT").write_bytes(b"a")
    (src / "other.txt").write_bytes(b"other")
    (dst / "a.TXT").write_bytes(b"b")
    args = dict(source_dir=str(src), destination_dir=str(dst), pattern="a.txt")
    skill = FilesSkill()
    assert (
        "Destination exists"
        in (await skill.execute("move_matching_files", args)).message
    )
    args["overwrite"] = True
    assert (
        decide(skill, "move_matching_files", args, {"targets": [dst / "a.TXT"]}).action
        == "confirm"
    )
    assert (await skill.execute("move_matching_files", dict(args, dry_run=True))).data[
        "count"
    ] == 1
    assert (await skill.execute("move_matching_files", args)).status == "success"
    journal.undo()
    assert (src / "a.TXT").read_bytes() == b"a" and (dst / "a.TXT").read_bytes() == b"b"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "answer", ["allow_once", "deny", "allow_session", "voice", "timeout"]
)
async def test_modal(answer, monkeypatch):
    from bridge.server import bridge

    broker = approval.Broker()
    broker.timeout = 0.1
    monkeypatch.setattr(approval, "broker", broker)
    monkeypatch.setattr(bridge, "clients", {1})

    async def send(payload):
        if payload["type"] != "approval.request":
            return
        ident = payload["id"]
        assert not broker.heard(ident, "yes please")
        if answer == "voice":
            assert broker.heard(ident, "go ahead")
        elif answer != "timeout":
            assert broker.respond(ident, answer)
        if answer != "timeout":
            assert not broker.respond(ident, "allow_once")

    monkeypatch.setattr(bridge, "broadcast", send)

    async def ask():
        return await approval.approve(
            None,
            "delete_path",
            {"path": "a"},
            decision=Decision("confirm", "delete", "delete:parent"),
        )

    assert await ask() == (answer not in ("deny", "timeout"))
    if answer == "allow_session":
        assert await ask() and approval.receipt.get()["channel"] == "session"


@pytest.mark.asyncio
async def test_tk(monkeypatch):
    monkeypatch.setattr(approval.broker, "grace", 0)
    with patch("skills.approval._ask", return_value=True):
        assert await approval.approve(None, "delete_path", {"path": "x"})
        assert approval.receipt.get()["channel"] == "tk"
