import asyncio
from unittest.mock import AsyncMock,Mock
import pytest
from core.config import settings
from skills import cards, policy, addons
from agent import intent


@pytest.fixture(autouse=True)
def storage(tmp_path,monkeypatch):
    monkeypatch.setattr(settings,"DATA_DIR",tmp_path)


def sample(**kw):
    return dict(dict(title="Today",kind="checklist",items=["Read"],accent="blue"),**kw)


@pytest.mark.parametrize("bad",[
    dict(kind="iframe"),dict(items=["<script>"]),dict(items=["https://example.org"]),
    dict(items=[]),dict(kind="metrics",items=["email"]),dict(url="test"),dict(items=["a","a"]),
    dict(title="a"*49),dict(items=["a"*111]),dict(items=list("abcdefgh"))
])
def test_invalid_design_rejected(bad):
    with pytest.raises(ValueError):
        cards.register(sample(**bad))
    assert not cards.read()


@pytest.mark.asyncio
@pytest.mark.parametrize("approved",[False,True])
async def test_approval(brain,monkeypatch,approved):
    design=AsyncMock(return_value=sample())
    approval=AsyncMock(return_value=approved)
    monkeypatch.setattr(cards,"design",design)
    monkeypatch.setattr(cards,"approve",approval)
    monkeypatch.setattr(intent,"assess",AsyncMock(return_value="create_card"))
    assert "create_card" in policy.OWNER_ONCE
    await brain.process("Create a card for reading")
    assert bool(cards.read())==approved
    design.assert_awaited_once()
    assert approval.await_args.args[2]["items"]==["Read"]


@pytest.mark.asyncio
async def test_cancel_during_review(monkeypatch):
    cancel=asyncio.Event()
    async def review(*a,**k):
        cancel.set()
        return True
    monkeypatch.setattr(cards,"design",AsyncMock(return_value=sample()))
    monkeypatch.setattr(cards,"approve",review)
    await cards.propose(Mock(),"Design",cancel)
    assert not cards.read()


def test_controls_and_phone():
    cards.register(sample())
    row,=cards.read()
    key=row["id"]
    cards.update(key,"check",0)
    cards.update(key,"wide")
    assert cards.panel(None,True)[0]["values"]==[1]
    assert cards.read()[0]["wide"]
    cards.update(key,"enabled")
    assert not cards.panel(None,True)
    with pytest.raises(ValueError):
        cards.update(key,"check",0)
    cards.update(key,"remove")
    assert not cards.read()
    cards.register(sample(kind="counters"))
    row,=cards.read()
    cards.update(row["id"],"plus",0)
    assert cards.panel(None)[0]["values"]==[1]


def test_sources_do_not_persist_values():
    cards.register(sample(kind="metrics",items=["model","ram"]))
    assert cards.panel(Mock(display_name="test"))[0]["values"][0]=="test"
    assert cards.read()[0]["values"]==[0,0]


def test_embed_runtime(monkeypatch,tmp_path):
    import socket
    from contextlib import nullcontext
    monkeypatch.setenv("LENA_ADDON_DIR",str(tmp_path))
    monkeypatch.setenv("OPENAI_API_KEY","not-for-the-child")
    monkeypatch.setattr(addons,"snapshot",lambda folder:"expected")
    monkeypatch.setattr(socket,"create_connection",lambda *args:nullcontext())
    monkeypatch.setattr(socket,"socket",Mock(return_value=nullcontext(Mock())))
    fake=Mock()
    fake.return_value.poll.return_value=None
    monkeypatch.setattr(addons.subprocess,"Popen",fake)
    row=dict(repo=addons.GEV,rev=addons.REV,enabled=True,body="expected",id="test")
    try:
        assert "Neural Core" in addons.launch(row)
        env=fake.call_args.kwargs["env"]
        assert "OPENAI_API_KEY" not in env
        assert set(env["GEV_EMBED_FRAME_ANCESTORS"].split())=={"http://tauri.localhost","https://tauri.localhost"}
        assert "--strictPort" in fake.call_args.args[0]
    finally:
        addons.stop("test")
    fake.return_value.terminate.assert_called_once()


@pytest.mark.asyncio
async def test_portable_card_requires_review(monkeypatch):
    design=AsyncMock()
    approval=AsyncMock(return_value=True)
    monkeypatch.setattr(cards,"design",design)
    monkeypatch.setattr(cards,"approve",approval)
    for data in [dict(version=2,card=sample()),dict(version=1,card=sample(script="alert(1)"))]:
        await cards.propose(Mock(),None,manifest=data)
    approval.assert_not_awaited()
    assert not cards.read()
    await cards.propose(Mock(),None,manifest=dict(version=1,card=sample()))
    approval.assert_awaited_once()
    design.assert_not_awaited()
    assert len(cards.read())==1
