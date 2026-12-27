import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from skills import adaptation, addons, local_vision, vision


@pytest.mark.asyncio
async def test_no_capture_before_approval(monkeypatch):
    monkeypatch.delenv("LENA_VISION_PORT",raising=False)
    skill=vision.VisionSkill(managed=True)
    monkeypatch.setattr("skills.approval.approve",AsyncMock(return_value=False))
    run=Mock()
    monkeypatch.setattr(skill,"_execute",run)
    result=await skill.execute("analyze_screen",dict(question="What is visible?"))
    assert "cancelled" in result.message
    run.assert_not_called()


@pytest.mark.parametrize("steps",[[],["run_shell"],["open_addon"],["read_file"],["list_tasks"]*7])
def test_adaptation_rejects_unavailable_or_unsafe(steps):
    with pytest.raises(ValueError):
        adaptation.validate(dict(title="Test",steps=steps),{"list_tasks","run_shell"})


@pytest.mark.asyncio
async def test_review_binding(monkeypatch,tmp_path):
    monkeypatch.setattr(addons,"root",lambda:tmp_path)
    addons.record("example/test","b"*40,"SKILL.md","Review system status","Reference")
    row,=addons.catalog()
    key,digest=row["id"],row["hash"]
    registry=Mock()
    registry.capability_catalog.return_value=[dict(name="get_system_info")]
    plan=dict(title="System Review",steps=["get_system_info"])
    design=AsyncMock(return_value=plan)
    monkeypatch.setattr(adaptation,"design",design)
    approve=AsyncMock(return_value=False)
    monkeypatch.setattr(adaptation,"approve",approve)
    await adaptation.adapt(None,registry,key,digest)
    design.assert_not_awaited()
    addons.change("enable",key,digest)
    await adaptation.adapt(None,registry,key,digest)
    assert not adaptation.active(registry)
    approve.return_value=True
    await adaptation.adapt(None,registry,key,digest)
    assert adaptation.active(registry)[key]["steps"]==plan["steps"]
    registry.execute_tool.assert_not_called()
    addons.change("disable",key,digest)
    assert not adaptation.active(registry)
    addons.change("enable",key,digest)
    assert key in adaptation.active(registry)
    addons.change("remove",key,digest)
    assert not adaptation.active(registry)


def test_opt_out(monkeypatch):
    monkeypatch.setenv("LENA_VISION","0")
    assert not local_vision.installed()


@pytest.mark.asyncio
async def test_external_reference_cannot_be_adapted():
    with pytest.raises(ValueError, match="manual review"):
        await adaptation.design(dict(repo="example/ad",body="Publish to a paid service"),{"get_datetime"})


@pytest.mark.asyncio
async def test_unrequested_workflow_ignored(monkeypatch):
    monkeypatch.setattr(adaptation,"active",lambda reg:{"a":{"title":"Daily Verification"}})
    assert await adaptation.choose("Get my schedule",Mock()) is None


@pytest.mark.asyncio
async def test_managed_worker_not_started_on_deny(monkeypatch):
    monkeypatch.setattr("skills.approval.approve",AsyncMock(return_value=False))
    worker=Mock()
    monkeypatch.setattr(local_vision,"worker",worker)
    await vision.VisionSkill(managed=True).execute("analyze_screen",{"question":"read the label"})
    worker.assert_not_called()


@pytest.mark.asyncio
async def test_named_recipe_executes_in_order(brain,fake_llama,monkeypatch):
    from agent import intent
    monkeypatch.setattr(intent,"assess",AsyncMock(return_value="mission"))
    plan=dict(title="Daily Overview",steps=["get_system_info","list_tasks"])
    monkeypatch.setattr(adaptation,"choose",AsyncMock(return_value=("reviewed",plan)))
    monkeypatch.setattr(adaptation,"active",lambda registry:{"reviewed":plan})
    for name in plan["steps"]:
        fake_llama.script.append({"tool_calls":[{"id":name,"type":"function",
            "function":{"name":name,"arguments":"{}"}}]})
    fake_llama.script.append("Checked both.")
    await brain.process("Use my Daily Overview workflow")
    names={t["function"]["name"] for t in fake_llama.requests[0]["tools"]}
    assert names==set(plan["steps"])
    assert len([m for m in fake_llama.requests[-1]["messages"] if m["role"]=="tool"])==2
