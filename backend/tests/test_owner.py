import time
from unittest.mock import AsyncMock, MagicMock

import pytest
from agent import ambient
from agent import follow_through as follow
from agent import missions as m
from agent import session_summary as summary
from mobile.routes import Routes
from skills import desktop_uia as ui
from tasks.store import TaskStore



@pytest.fixture(autouse=True)
def profile(tmp_path, monkeypatch):
    monkeypatch.setattr(m.settings, "DATA_DIR", tmp_path)
    monkeypatch.setattr(follow, "VERIFICATION_PATH", tmp_path / "checks.json")
    monkeypatch.setattr(
        summary,
        "summarize_open_commitments",
        lambda: [{"text": "item", "age_hours": 48}],
    )
    monkeypatch.setattr(
        summary, "_session_summary_cache", summary.SessionSummaryCache()
    )


def test_history_and_followup(tmp_path, monkeypatch):
    store = TaskStore(tmp_path)
    row, _ = store.create("Check soil")
    store.complete(row["id"], "Confirmed")
    s = summary.generate_session_summary()
    assert "Check soil" in s and "48 days" not in s and "2.0 days" in s
    # Multiple schedules can share one Windows clock tick.
    monkeypatch.setattr(follow.time, "time_ns", lambda: 123)
    watcher = follow.FollowThrough()
    watcher.schedule("complete_task", row["id"], 0)
    watcher.schedule("create_task", "missing", 0)
    watcher.cancel(watcher.schedule("create_task", "cancel", 0))
    assert sorted(follow.FollowThrough().inspect_due()) == [False, True]
    assert not follow.FollowThrough().get_due()


def test_ambient_context():
    c = ambient.AmbientContext()
    data = dict(timestamp=time.time(), system_state=dict(disk_free_gb=2))
    c.snapshots.append(data)
    assert not m.ambient_enabled()
    m.flag("ambient", True)
    assert m.ambient_enabled()
    assert ambient.check_proactive_opportunities(data, c)
    assert "disk" in c.get_context_for_prompt()
    assert not ambient.check_proactive_opportunities(data, c)
    m.flag("paused", True)
    assert not m.ambient_enabled()


def test_goal_repair_and_limit(monkeypatch, tmp_path):
    row, _ = TaskStore(tmp_path).create("Open test task")
    key = m.create("Develop a plan", 24, 1, tasks=True)
    m.update(key, "feedback", "Keep it short")
    content = dict(
        work="Water on dry days",
        plan="Check daily",
        next_step="Measure",
        lesson="Observe",
    )
    model = MagicMock(side_effect=[{}, content, {"valid": True}])
    monkeypatch.setattr(m.manager, "generate", model)
    assert "report" in m.tick()
    assert m.load()[key]["state"] == "finished"
    assert model.call_args_list[1].args[1]["owner_feedback"] == "Keep it short"
    assert row["title"] in str(model.call_args_list[1].args[1])
    assert m.tick() is None
    with pytest.raises(ValueError):
        m.update(key, "resume")


def test_goal_retry(monkeypatch):
    key = m.create("weekly", 168, 8)
    monkeypatch.setattr(m.manager, "generate", MagicMock(side_effect=TimeoutError))
    for i in range(3):
        m.tick()
        rows = m.load()
        assert rows[key]["failures"] == i + 1
        rows[key]["due"] = 0
        m.save(rows)
    assert m.load()[key]["state"] == "paused"


def test_pause_during_work(monkeypatch):
    key = m.create("weekly", 168, 5)

    def run(row):
        m.update(key, "pause")
        return {"work": "discard"}

    monkeypatch.setattr(m, "prepare", run)
    m.tick()
    assert m.load()[key]["history"] == []


def test_expired_lease_is_not_replayed():
    key = m.create("weekly", 168, 1)
    assert m.claim()
    assert not m.claim()
    rows = m.load()
    rows[key]["due"] = 0
    m.save(rows)
    assert not m.claim()
    assert m.load()[key]["state"] == "paused"


def test_owner_pause():
    m.create("weekly", 168, 1)
    assert "Paused" in m.phone({"action": "pause"})
    assert not m.claim()
    with pytest.raises(ValueError):
        m.phone({"action": "resume"})
    m.flag("paused", False)
    assert m.claim()


def test_control_identity():
    a = ui._El("Approve", "Button", 10, 10, False)
    b = a._replace(x=55)
    assert ui._find(None, "Approve", [a, b]) is None


def test_research_limits(monkeypatch):
    from skills.web_search import WebSearchSkill

    hit = lambda name: dict(url="https://" + name + "/", snippet="Evidence")
    fake = MagicMock()
    fake.data = {"results": [hit("example.org"), hit("www.example.org")]}
    call = MagicMock(return_value=fake)
    monkeypatch.setattr(WebSearchSkill, "_execute", call)
    with pytest.raises(ValueError):
        m.research("public topic")
    fake.data["results"].append(hit("example.com"))
    assert len(m.research("public topic")) == 2
    assert call.call_args.args[1] == {"query": "public topic", "max_results": 6}


def test_no_untargeted_submission(monkeypatch):
    fake = MagicMock()
    monkeypatch.setattr(ui, "_uia", lambda: fake)
    assert "error" in ui.DesktopUIASkill()._prepare("desktop_keys", dict(keys="enter"))


def test_control_moved(monkeypatch):
    user = MagicMock()
    user.user32.GetForegroundWindow.return_value = 42
    monkeypatch.setattr(ui.ctypes, "windll", user, raising=False)
    win = MagicMock(Name="Example")
    control = ui._El("Submit", "Button", 10, 20, False)
    monkeypatch.setattr(ui, "_snapshot", lambda *a, **kwargs: [control._replace(x=56)])
    with pytest.raises(ValueError):
        ui._recheck(win, dict(hwnd=42, window="Example", control=control))


def test_run_measure():
    assert "95%" in m.reliability(dict(completed=19, failed_runs=1))
    assert "%" not in m.reliability(dict(completed=0))


def test_recent_folder(tmp_path):
    path = tmp_path / "garden.txt"
    path.write_text("Sample")
    assert ambient.get_recent_files(str(tmp_path)) == [str(path)]


def test_vision_endpoint(monkeypatch):
    from skills.vision import VisionSkill, sidecar

    monkeypatch.setenv("LENA_VISION_PORT", "8082")
    assert sidecar() == "http://127.0.0.1:8082"
    monkeypatch.setattr(
        "core.server.read_props", lambda url: {"modalities": {"vision": False}}
    )
    assert not VisionSkill()._vision_available()
    monkeypatch.setattr(
        "core.server.read_props", lambda url: {"modalities": {"vision": True}}
    )
    assert VisionSkill()._vision_available()
    monkeypatch.setenv("LENA_VISION_PORT", "https://example.org")
    with pytest.raises(ValueError):
        sidecar()
    monkeypatch.setenv("LENA_VISION", "0")
    assert not sidecar()


@pytest.mark.asyncio
async def test_sidecar_capture_requires_consent(monkeypatch):
    from skills.vision import VisionSkill

    monkeypatch.setenv("LENA_VISION_PORT", "8082")
    monkeypatch.setattr("skills.approval.approve", AsyncMock(return_value=False))
    skill = VisionSkill()
    call = MagicMock()
    monkeypatch.setattr(skill, "_execute", call)
    result = await skill.execute("analyze_screen", {"question": "What is visible?"})
    assert "cancelled" in result.message
    call.assert_not_called()
