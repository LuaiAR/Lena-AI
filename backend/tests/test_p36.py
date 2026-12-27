"""p36: headless Blender skill (blender_run_script / blender_render / blender_open)."""
import asyncio
import subprocess
from pathlib import Path

import pytest

from skills.blender import BlenderSkill, _render_candidates


class FakeBlender:
    """Records the CLI args the skill builds; returns canned output."""

    def __init__(self, rc=0, output="Blender 4.2.0\nSaved: OK", on_run=None):
        self.rc = rc
        self.output = output
        self.calls = []
        self.on_run = on_run  # callable(args) -> (rc, output) override

    def __call__(self, args, timeout):
        self.calls.append((list(args), timeout))
        if self.on_run:
            return self.on_run(args)
        return self.rc, self.output


def make_skill(tmp_path, rc=0, output="Blender 4.2.0", on_run=None, exe=Path("C:/Blender/blender.exe")):
    fake = FakeBlender(rc, output, on_run)
    skill = BlenderSkill(finder=lambda: exe)
    skill._run = fake  # type: ignore[method-assign]
    return skill, fake


def write(path: Path, text="x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# --- tool surface ---------------------------------------------------------


def test_tools_advertise_blender_verb():
    skill = BlenderSkill(finder=lambda: None)
    names = [t["function"]["name"] for t in skill.get_tools()]
    assert names == ["blender_status", "blender_run_script", "blender_render", "blender_open"]


# --- graceful degradation (goal: never falsely claim inability) ------------


@pytest.mark.asyncio
async def test_status_reports_not_installed(tmp_path):
    skill, _ = make_skill(tmp_path, exe=None)
    res = await skill.execute("blender_status", {})
    assert res.status.value == "success"  # not an error: truth, not refusal
    assert res.data["installed"] is False
    assert "not installed" in res.message


@pytest.mark.asyncio
async def test_status_reports_version_when_installed(tmp_path):
    skill, _ = make_skill(tmp_path, output="Blender 4.2.1 (hash abc)")
    res = await skill.execute("blender_status", {})
    assert res.data["installed"] is True
    assert "4.2.1" in res.message


@pytest.mark.asyncio
async def test_run_script_without_blender_stays_truthful(tmp_path):
    skill, fake = make_skill(tmp_path, exe=None)
    res = await skill.execute("blender_run_script", {"script_path": "x.py"})
    assert res.status.value == "error"
    assert "not installed" in res.message
    assert fake.calls == []


# --- script execution ------------------------------------------------------


@pytest.mark.asyncio
async def test_run_script_builds_headless_cli(tmp_path):
    script = write(tmp_path / "s.py", "import bpy")
    skill, fake = make_skill(tmp_path)
    res = await skill.execute("blender_run_script", {"script_path": str(script)})
    assert res.status.value == "success"
    args, timeout = fake.calls[0]
    assert args[:2] == ["--background", "--python"]
    assert args[-1] == str(script)
    assert timeout == 180


@pytest.mark.asyncio
async def test_run_script_with_blend_inserts_scene(tmp_path):
    script = write(tmp_path / "s.py")
    blend = write(tmp_path / "scene.blend")
    skill, fake = make_skill(tmp_path)
    res = await skill.execute("blender_run_script",
                              {"script_path": str(script), "blend_path": str(blend),
                               "timeout_seconds": 42})
    assert res.status.value == "success"
    args, timeout = fake.calls[0]
    assert args == ["--background", str(blend), "--python", str(script)]
    assert timeout == 42


@pytest.mark.asyncio
async def test_run_script_missing_file_points_at_the_fix(tmp_path):
    skill, fake = make_skill(tmp_path)
    res = await skill.execute("blender_run_script", {"script_path": str(tmp_path / "nope.py")})
    assert res.status.value == "error"
    assert "write_code_file" in res.message
    assert fake.calls == []


@pytest.mark.asyncio
async def test_run_script_failure_returns_console_tail(tmp_path):
    script = write(tmp_path / "s.py")
    skill, _ = make_skill(tmp_path, rc=1, output="Traceback: NameError bpy")
    res = await skill.execute("blender_run_script", {"script_path": str(script)})
    assert res.status.value == "error"
    assert "exit 1" in res.message
    assert "NameError" in res.message  # model can self-repair from the tail


@pytest.mark.asyncio
async def test_run_script_timeout_is_reported(tmp_path):
    script = write(tmp_path / "s.py")

    def boom(args, timeout=None):
        raise subprocess.TimeoutExpired(cmd="blender", timeout=timeout or 1)

    skill, _ = make_skill(tmp_path, on_run=boom)
    res = await skill.execute("blender_run_script", {"script_path": str(script)})
    assert res.status.value == "error"
    assert "timeout" in res.message


# --- rendering ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_render_verifies_output_file(tmp_path):
    blend = write(tmp_path / "scene.blend")
    out = tmp_path / "renders" / "frame.png"

    def produce(args):
        # Blender writes render_0001.png-style names; emulate zero padding.
        (tmp_path / "renders").mkdir(exist_ok=True)
        (tmp_path / "renders" / "frame_0001.png").write_bytes(b"\x89PNG" + b"0" * 50)
        return 0, "Saved:"

    skill, fake = make_skill(tmp_path, on_run=produce)
    res = await skill.execute("blender_render",
                              {"blend_path": str(blend), "output_path": str(out)})
    assert res.status.value == "success", res.message
    assert res.data["files"] and Path(res.data["files"][0]).stat().st_size > 0
    args, timeout = fake.calls[0]
    assert "-f" in args and args[args.index("-f") + 1] == "1"
    assert timeout == 600


@pytest.mark.asyncio
async def test_render_animation_uses_dash_a(tmp_path):
    blend = write(tmp_path / "scene.blend")
    skill, fake = make_skill(tmp_path, on_run=lambda a: (0, "Saved"))
    # create the expected frame files so verification passes
    (tmp_path / "anim_0001.png").write_bytes(b"x" * 10)
    res = await skill.execute("blender_render", {
        "blend_path": str(blend), "output_path": str(tmp_path / "anim_#.png"),
        "animation": True})
    assert res.status.value == "success", res.message
    args, _ = fake.calls[0]
    assert "-a" in args and "-f" not in args


@pytest.mark.asyncio
async def test_render_never_overwrites_existing_file(tmp_path):
    blend = write(tmp_path / "scene.blend")
    out = tmp_path / "frame.png"
    out.write_bytes(b"original")
    skill, fake = make_skill(tmp_path, on_run=lambda a: (0, "Saved"))
    res = await skill.execute("blender_render",
                              {"blend_path": str(blend), "output_path": str(out)})
    assert res.status.value == "error"  # no new file was produced by the fake
    # The original must be untouched and the CLI aimed at a NEW path.
    assert out.read_bytes() == b"original"
    args, _ = fake.calls[0]
    aimed = args[args.index("--render-output") + 1]
    assert aimed != str(out) and "_" in Path(aimed).stem


@pytest.mark.asyncio
async def test_render_missing_blend(tmp_path):
    skill, fake = make_skill(tmp_path)
    res = await skill.execute("blender_render",
                              {"blend_path": str(tmp_path / "ghost.blend"),
                               "output_path": str(tmp_path / "o.png")})
    assert res.status.value == "error"
    assert fake.calls == []


# --- open + misc -------------------------------------------------------------


@pytest.mark.asyncio
async def test_open_launches_gui_detached(tmp_path, monkeypatch):
    skill, fake = make_skill(tmp_path)
    launched = {}

    class FakeProc:
        pid = 4242

    def popen(args, **kw):
        launched["args"] = args
        launched["kw"] = kw
        return FakeProc()

    monkeypatch.setattr("skills.blender.subprocess.Popen", popen)
    res = await skill.execute("blender_open", {})
    assert res.status.value == "success"
    assert "4242" in res.message
    if launched.get("kw", {}).get("creationflags") is not None:
        assert launched["kw"]["creationflags"] & 0x200  # DETACHED_PROCESS


def test_render_candidates_finds_zero_padded_and_bare(tmp_path):
    (tmp_path / "shot_0007.png").write_bytes(b"a")
    (tmp_path / "shot7.png").write_bytes(b"bb")
    cands = _render_candidates(tmp_path / "shot.png", 7)
    names = {p.name for p in cands}
    assert {"shot_0007.png", "shot7.png"} <= names


@pytest.mark.asyncio
async def test_unknown_tool_is_error(tmp_path):
    skill, _ = make_skill(tmp_path)
    res = await skill.execute("blender_self_destruct", {})
    assert res.status.value == "error"
