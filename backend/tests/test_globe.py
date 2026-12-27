import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from skills import globe, policy


def step(**kwargs):
    return dict(dict(place="City", lat=24, lon=46, km=50, layers=["flights"], style="normal",
                     target="none", identifier="", cockpit=False, source=0), **kwargs)


@pytest.mark.parametrize("bad", [dict(lat=91),dict(lon=float("nan")),dict(km=-4),
                                 dict(layers=["javascript:"]),dict(style="raw"),dict(source=1),
                                 dict(cockpit=True),dict(target="aircraft"),dict(url="http://example.test")])
def test_reject_bad_plan(bad):
    with pytest.raises(ValueError):
        globe.validate(dict(steps=[step(**bad)]), [])


def test_tracking():
    row = step(target="aircraft",identifier="ABC123",cockpit=True)
    view = globe.validate(dict(steps=[row]), [])[0][1]
    assert view["follow"] == dict(kind="aircraft",id="ABC123",cockpit=True)
    assert policy.owner_reason("learn_skill",{}) and "learn_skill" in policy.OWNER_ONCE


@pytest.mark.asyncio
async def test_ack(monkeypatch):
    async def send(packet):
        globe.acknowledge(dict(id="stale",ok=True))
        assert not globe.PENDING[packet["id"]].done()
        globe.acknowledge(dict(id=packet["id"],ok=True))
    monkeypatch.setattr(globe,"publish",send)
    assert await globe.display("test",{},lambda:False)
    assert not await globe.display("test",{},lambda:True)
    assert not globe.PENDING


@pytest.mark.asyncio
@pytest.mark.parametrize("mode",["disabled","denied","success","no-data","failed"])
async def test_chain(monkeypatch,mode):
    bot = SimpleNamespace()
    reg = Mock()
    reg.capability_catalog.return_value = [dict(name="open_addon")]
    reg.execute_tool = AsyncMock(return_value=SimpleNamespace(status=SimpleNamespace(value="error"),message="Denied"))
    monkeypatch.setattr(globe.addons,"catalog",lambda:[dict(repo=globe.addons.GEV,id="app",
                      enabled=mode!="disabled",running=mode!="denied")])
    monkeypatch.setattr(globe,"publish",AsyncMock())
    monkeypatch.setattr(globe,"plan_views",AsyncMock(return_value=([("Test",{},0)],"")))
    show=AsyncMock(return_value=mode=="success")
    monkeypatch.setattr(globe,"display",show)
    answer,rows=await globe.operate(bot,reg,"test","globe_news" if mode=="no-data" else "globe",asyncio.Event())
    assert bool(answer)
    assert show.await_count==int(mode in ("success","failed"))
    assert hasattr(bot,"last_globe")== (mode=="success")
    if mode=="denied":
        reg.execute_tool.assert_awaited_once_with("open_addon",dict(id="app"))
        assert answer=="Denied"


@pytest.mark.asyncio
async def test_phone_globe_beats_launcher(tmp_path,monkeypatch):
    from mobile.gateway import History
    from mobile.routes import Routes
    route=Routes(tmp_path,tmp_path,"")
    history=History()
    history.sync=history.shared=True
    route.shared_turn=AsyncMock()
    monkeypatch.setattr("mobile.launcher.app_request",Mock(return_value={"kind":"launch"}))
    monkeypatch.setattr("agent.intent.assess",AsyncMock(return_value="globe"))
    await route("a"*64,"chat",dict(text="Open God's Eye View",phoneAction="a"*36),history,AsyncMock())
    route.shared_turn.assert_awaited_once()


@pytest.mark.asyncio
async def test_plan_filters(monkeypatch):
    import json
    from agent import intent
    client = AsyncMock()
    monkeypatch.setattr(intent,"client_for_router",lambda:client)
    for steps in [["desktop_elements"],["missing"],["desktop_elements"]*7]:
        response = Mock()
        response.json.return_value={"choices":[{"message":{"content":json.dumps(dict(steps=steps))}}]}
        client.__aenter__.return_value.post.return_value=response
        actual=await intent.sequence("inspect", [{"function":{"name":"desktop_elements"}}])
        assert actual == (steps if steps==["desktop_elements"] else [])
