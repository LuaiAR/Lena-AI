from unittest.mock import AsyncMock

import pytest
from agent import orchestrator, planning
from skills.base import SkillResult, SkillResultStatus as Status
from skills.file_tools import page


def test_pair_is_literal_and_scoped():
    base = r"Work only inside D:\My Folder. "
    ask = "Read primary.log first. If missing, read backup.log instead."
    assert planning.read_pair(base + ask) == (r"D:\My Folder\primary.log", r"D:\My Folder\backup.log")
    for text in ("Never " + ask, ask + " Delete it.", ask.replace("missing", "blocked"),
                 ask.replace("backup", "../backup"), ask.replace("backup", "primary")):
        assert not planning.read_pair(text)


@pytest.mark.asyncio
@pytest.mark.parametrize("initial,count", [("ok", 1), ("missing", 2), ("denied", 1), ("directory", 1)])
async def test_conditional_read(brain, fake_llama, monkeypatch, tmp_path, initial, count):
    primary = tmp_path / "first.txt"
    if initial == "ok":
        primary.write_bytes(b"alpha")
    elif initial == "directory":
        primary.mkdir()
    (tmp_path / "next.txt").write_bytes(b"beta")

    async def dispatch(name, args):
        assert name == "read_file"
        if initial == "denied":
            return SkillResult(status=Status.ERROR, message="Access denied")
        return page(tmp_path / args["path"])

    spy = AsyncMock(side_effect=dispatch)
    monkeypatch.setattr(orchestrator.skill_registry, "execute_tool", spy)
    fake_llama.script.append("Finished.")
    await brain.process("Read first.txt first. If missing, read next.txt instead.")
    assert [call.args[1]["path"] for call in spy.await_args_list] == ["first.txt", "next.txt"][:count]
