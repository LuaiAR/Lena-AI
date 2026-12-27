import asyncio
import json
import os
import time
from unittest.mock import AsyncMock, patch

import pytest

from agent import orchestrator, work_scope
from bridge.signals import receipts
from core.config import settings
from skills import processes
from skills.base import SkillResult, SkillResultStatus as Status

REQUEST = "the Model is located under D: drive - blender model and its name is Example Character - Blend.7z"
ARCHIVE = r"D:\blender model\Example Character - Blend.7z"


def test_explicit_file(monkeypatch):
    monkeypatch.setattr(work_scope, "locate", lambda name: r"I:\Apps\Blender\blender.exe")
    scope = work_scope.resolve(REQUEST)
    assert scope.path == ARCHIVE
    assert work_scope.source(REQUEST + ". List the .blend member using tar -tf.") == ARCHIVE
    assert "blender.exe" in scope.hint()
    assert work_scope.resolve("animate it", REQUEST).path == ARCHIVE
    assert not work_scope.resolve("hello", REQUEST).path
    assert scope.conflict("run_python", {"code": "load('Hero.fbx')"})
    assert scope.conflict("run_shell", {"command": "tar -tf 'Other - Blend.7z'"})
    assert scope.conflict("get_file_info", {"path": ARCHIVE.replace("D:", "C:")})
    assert not scope.conflict("get_file_info", {"path": ARCHIVE.replace("\\", "/")})
    assert not scope.conflict("run_shell", {"command": f"tar -tf '{ARCHIVE}'"})
    assert not scope.conflict("run_python", {"code": "load('Hero.blend')"})
    direct = work_scope.resolve(r'Use "D:\hero.blend"')
    assert direct.conflict("open_app_or_url", {"target": r"C:\hero.blend"})
    assert direct.conflict("run_python", {"code": "load('Other.blend')"})
    assert not direct.conflict("read_file", {"path": r"d:\HERO.blend"})
    assert not work_scope.resolve("compare one.fbx and two.blend").path


def test_safe_receipts():
    rows = receipts([dict(tool="run_shell", status="error", message=m)
                     for m in ["Execution timed out", "Exit code 4", "Application not found. secret"]])
    assert "timed out" in rows[0]["detail"]
    assert "exit code 4" in rows[1]["detail"]
    assert "secret" not in rows[2]["detail"]


@pytest.mark.skipif(os.name != "nt", reason="Uses Windows system tar")
def test_model_archive_info(tmp_path):
    import zipfile
    from skills.files import FilesSkill
    path = tmp_path / "Zoë - Blend.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("model/Hero.blend", b"fixture")
        archive.writestr("model/Hero.fbx", b"alternative")
        archive.writestr("model/texture.png", b"fixture")
    result = FilesSkill()._get_file_info(str(path))
    assert result.data["archive"] == dict(verified=True, entry_count=3, matching_count=1,
                                          matching_models=["model/Hero.blend"])
    assert not (tmp_path / "model").exists()
    path.write_bytes(b"broken")
    assert not FilesSkill()._get_file_info(str(path)).data["archive"]["verified"]


def test_read_only_discovery_and_listing():
    scope = work_scope.Scope(ARCHIVE, True, lookup_only=True)
    assert scope.prepare("open_app_or_url", {"target": "Blender"}) == {"target": "resolve:Blender"}
    cmd = dict(command=f'tar -tf "{ARCHIVE}"')
    data = dict(stdout="a/\na/Hero.blend\na/map.jpg\n", returncode=0, truncated=False)
    assert scope.listing("run_shell", cmd, data) == dict(entry_count=3, matching_count=1,
                                                         matching_models=["a/Hero.blend"])
    assert not scope.listing("run_shell", cmd, dict(data, truncated=True))
    assert not scope.listing("run_shell", {"command": cmd["command"] + " | more"}, data)


@pytest.mark.asyncio
async def test_wrong_source_recovery(brain, fake_llama, monkeypatch):
    monkeypatch.setattr(work_scope, "locate", lambda _: r"I:\Blender\blender.exe")
    monkeypatch.setattr(settings, "TURN_MAX_SECONDS", .2)
    monkeypatch.setattr(settings, "MAX_TOOL_ITERATIONS", 1)
    for command in ["tar -tf 'Hero - FBX.7z'", f"tar -tf '{ARCHIVE}'"]:
        fake_llama.script.append(dict(tool_calls=[dict(id="x", type="function", function=dict(
            name="run_shell", arguments=json.dumps({"command": command})))]))
    fake_llama.script.append("Listed.")
    async def dispatch(name, args):
        assert processes.foreground.get()[0]
        await asyncio.sleep(.3)
        return SkillResult(status=Status.SUCCESS, message="Listed file")
    with patch.object(orchestrator.skill_registry, "execute_tool", new_callable=AsyncMock,
                      side_effect=dispatch) as tool:
        assert "Listed." in await brain.process(REQUEST)
    assert tool.await_count == 1
    assert ARCHIVE in tool.await_args.args[1]["command"]
    assert "Wrong model source" in str(fake_llama.requests[1]["messages"])
    assert processes.foreground.get() is None


@pytest.mark.asyncio
async def test_foreground_cancel(tmp_path):
    cancel = asyncio.Event()
    token = processes.foreground.set((True, cancel, time.perf_counter()+10))
    try:
        marker = tmp_path / "ready"
        job = asyncio.create_task(asyncio.to_thread(processes.run, "run_python", {
            "code": "import time;open('ready','w').close();time.sleep(15)", "cwd": str(tmp_path)}))
        async with asyncio.timeout(6):
            while not marker.exists():
                await asyncio.sleep(.02)
            cancel.set()
            result = await job
        assert result.message == "Command cancelled"
        assert not result.data["timed_out"]
    finally:
        cancel.set()
        processes.foreground.reset(token)


@pytest.mark.skipif(os.name != "nt", reason="DesktopSkill needs Windows")
def test_lookup_without_launch(monkeypatch):
    from skills.desktop import DesktopSkill
    from skills import installed_apps
    monkeypatch.setattr(installed_apps, "_registered", lambda _: [])
    monkeypatch.setattr(installed_apps.shutil, "which", lambda _: None)
    monkeypatch.setattr(installed_apps, "_shortcuts", lambda _: [
        ((4, 2), "old.exe"), ((5, 2), "new.exe")])
    with patch("os.startfile") as launch:
        skill = DesktopSkill()
        assert skill._open_target("resolve:Blender").data["path"] == "new.exe"
        launch.assert_not_called()
        skill._open_target("Blender")
        launch.assert_called_once_with("new.exe")
