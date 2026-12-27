"""p37: project mode - persistent per-project working sets.

Covers the store (persistence, validation, caps), the three tools (including
the task-store join) and the orchestrator wiring: registration, the compact
turn-context injection and the no-op case when no projects exist.
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.projects_db import MAX_DECISIONS, ProjectsDB
from skills.projects_skill import ProjectsSkill
from tasks.store import TaskStore


@pytest.fixture
def db(tmp_path):
    return ProjectsDB(tmp_path)


@pytest.fixture
def skill(db, tmp_path):
    return ProjectsSkill(db, TaskStore(tmp_path))


def run(skill, tool, **args):
    import asyncio
    return asyncio.run(skill.execute(tool, args))


# --- store ---------------------------------------------------------------

def test_upsert_create_then_update(db):
    row, created = db.upsert("Blender rig", objective="Rig the character")
    assert created and row["status"] == "active" and row["objective"] == "Rig the character"
    row, created = db.upsert("blender  rig", state="Left arm IK done", decisions=["Use IK for arms"])
    assert not created
    assert row["name"] == "Blender rig"  # original display name kept
    assert row["state"] == "Left arm IK done"
    assert len(row["decisions"]) == 1
    assert len(db.all()) == 1  # normalized key deduplicates


def test_persistence_across_instances(tmp_path):
    db = ProjectsDB(tmp_path)
    db.upsert("P1", objective="obj", state="s", files=["a.py", "b.py"])
    db.upsert("P1", state="second save")  # overwrite -> previous version archived
    fresh = ProjectsDB(tmp_path)
    row = fresh.get("P1")
    assert row["objective"] == "obj" and row["state"] == "second save"
    assert row["files"] == ["a.py", "b.py"]
    backup = tmp_path / "projects" / "projects.bak"
    assert backup.exists(), "previous version must be archived before overwrite"


def test_files_deduped_and_capped(db):
    db.upsert("P", files=[f"f{i}.py" for i in range(40)])
    row = db.get("P")
    assert len(row["files"]) == 30  # cap keeps the newest
    assert row["files"][0] == "f10.py"


def test_decisions_capped(db):
    db.upsert("P", decisions=[f"d{i}" for i in range(25)])
    row = db.get("P")
    assert len(row["decisions"]) == MAX_DECISIONS
    assert row["decisions"][-1]["text"] == "d24"


def test_invalid_values_rejected(db):
    for kwargs in ({"name": "  "}, {"name": "x", "status": "weird"},
                   {"name": "x", "objective": "y" * 501}):
        args = {"name": "p"}
        args.update(kwargs)
        with pytest.raises(ValueError):
            db.upsert(**args)
    assert db.all() == []


def test_corrupt_file_starts_fresh(db, tmp_path):
    db.upsert("P")
    (tmp_path / "projects" / "projects.json").write_text("{ not json", encoding="utf-8")
    assert db.all() == []  # unreadable file degrades gracefully, never raises


# --- tools ---------------------------------------------------------------

def test_update_list_brief(skill, db):
    res = run(skill, "update_project", name="Engine", objective="Rebuild renderer",
              state="Parser done", decisions=["Chose Vulkan"], files=["backend/r.py"])
    assert res.status.value == "success" and res.message.startswith("Project created")
    res = run(skill, "update_project", name="Engine", state="Shader cache broken")
    assert res.message.startswith("Project updated")
    assert res.data["state"] == "Shader cache broken"
    assert res.data["recent_decisions"] == ["Chose Vulkan"]

    res = run(skill, "list_projects")
    assert res.data and res.data[0]["name"] == "Engine" and res.data[0]["open_tasks"] == 0

    res = run(skill, "project_brief", name="Engine")
    assert res.data["open_tasks"] == 0 and res.data["files"] == ["backend/r.py"]

    res = run(skill, "project_brief", name="Nope")
    assert res.status.value == "error" and res.data["hint"]


def test_tool_argument_validation(skill):
    res = run(skill, "update_project", name="X", surprise=1)
    assert res.status.value == "error"
    res = run(skill, "update_project", name="X", decisions="not a list")
    assert res.status.value == "error"
    res = run(skill, "project_brief")
    assert res.status.value == "error"  # missing required name


def test_task_join_by_project_name(tmp_path):
    db = ProjectsDB(tmp_path)
    tasks = TaskStore(tmp_path)
    db.upsert("Engine", objective="Rebuild renderer")
    tasks.create("Parser", project="Engine")
    done, _ = tasks.create("Shader cache", project="Engine")
    tasks.complete(done["id"], result="ok")
    skill = ProjectsSkill(db, tasks)
    res = run(skill, "list_projects")
    assert res.data[0]["open_tasks"] == 1  # the completed task does not count


# --- orchestrator wiring ---------------------------------------------------

@pytest.mark.asyncio
async def test_skill_registered_and_in_inventory(brain):
    names = {t["function"]["name"] for t in brain._session_tools}
    assert {"update_project", "list_projects", "project_brief"} <= names
    assert "update_project" in brain.stable_system_prompt  # compact inventory


@pytest.mark.asyncio
async def test_project_context_empty_without_projects(brain, tmp_path):
    brain._projects_db = ProjectsDB(tmp_path)
    assert brain._project_context() == ""


@pytest.mark.asyncio
async def test_project_context_and_turn_injection(brain, tmp_path):
    brain._projects_db = ProjectsDB(tmp_path)
    brain._projects_db.upsert("Blender rig", objective="Rig the character",
                              state="Arms IK done", status="active")
    brain._projects_db.upsert("Old job", objective="Done thing", status="done")
    context = brain._project_context()
    assert "Blender rig" in context and "Arms IK done" in context
    assert "Old job" not in context  # only active projects surface

    brain.short_memory.add("user", "continue the rig work")
    messages, _ = await brain._build_messages("continue the rig work")
    assert "Ongoing projects" in messages[-1]["content"]
    assert "Blender rig" in messages[-1]["content"]


@pytest.mark.asyncio
async def test_store_failure_does_not_break_turn(brain, monkeypatch):
    class Broken(ProjectsDB):
        def all(self, status=None):
            raise OSError("disk on fire")
    brain._projects_db = Broken(Path("."))
    assert brain._project_context() == ""
