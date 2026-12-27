import asyncio
import json
from unittest.mock import Mock
import pytest
from agent import profiles
from skills import addons, policy
from core.config import settings
from bridge import graph


@pytest.fixture(autouse=True)
def isolated(tmp_path,monkeypatch):
    monkeypatch.setattr(settings,"DATA_DIR",tmp_path)
    monkeypatch.setenv("LENA_ADDON_DIR",str(tmp_path/"extensions"))


@pytest.mark.parametrize("url",["http://github.com/user/test","https://github.com.evil/a/b","https://github.com/a/b/tree/main/../test","file:///readme"])
def test_only_public_github(url):
    with pytest.raises(ValueError):
        addons.source(url)


@pytest.mark.asyncio
async def test_reference_lifecycle(monkeypatch):
    revision="a"*40
    calls=[]
    def fetch(url,limit):
        calls.append(url)
        return json.dumps({"sha":revision}).encode() if len(calls)==1 else b"Untrusted reference"
    monkeypatch.setattr(addons,"fetch",fetch)
    addons.install("https://github.com/example/sample/blob/main/example/SKILL.md")
    row,=addons.catalog()
    assert revision in calls[1] and not row["enabled"]
    async def read():
        return await addons.Addons().execute("read_addon",dict(id=row["id"]))
    assert not (await read()).data
    addons.change("enable",row["id"],row["hash"])
    assert (await read()).data["untrusted_reference"]=="Untrusted reference"
    with pytest.raises(ValueError):
        addons.change("open",row["id"],row["hash"])
    addons.change("disable",row["id"],row["hash"])
    assert not (await read()).data
    addons.change("remove",row["id"],row["hash"])
    assert not addons.catalog()


def test_no_implicit_execution():
    for name in ("install_addon","open_addon"):
        assert name in policy.OWNER_ONCE and policy.owner_reason(name,{})


def test_styles_and_routing():
    p=profiles.preferences()
    for style in profiles.STYLES:
        profiles.save(dict(p,style=style))
        assert profiles.preferences()["style"]==style
    assert "short sentences" in profiles.style_prompt(p,True)
    with pytest.raises(ValueError):
        profiles.save(dict(p,routes={"request":"untrusted"}))


def test_catalog_groups():
    records=[dict(type="note",key=i,label="sample",excerpt=f"galaxy research {i}") for i in (1,2)]
    data=graph.build({"note":records})
    assert data["edges"] and "galaxy" in data["nodes"][0]["topics"]


@pytest.mark.asyncio
async def test_live_context_survives(monkeypatch):
    monkeypatch.setattr(profiles,"request",lambda *args:"tag")
    monkeypatch.setattr("core.server.read_props",lambda url:{})
    monkeypatch.setattr(settings,"LLM_DISPLAY_NAME","initial")
    for k in ("LLM_DISPLAY_NAME","LENA_MODEL_FILE","LENA_MODEL_NOTICE","LENA_MMPROJ"):
        monkeypatch.setenv(k,"")
    folder=profiles.models.control()
    folder.mkdir()
    (folder/"result.json").write_text(json.dumps(dict(token="tag",model="other.gguf",display="Other",projector="",notice="OK")))
    bot=Mock(model="lena-brain",llama_url="http://127.0.0.1:8080/v1",model_file="old",short_memory=["topic"])
    assert await profiles.switch_live(bot,"other")=="OK"
    assert bot.short_memory==["topic"] and bot.display_name=="Other"


@pytest.mark.asyncio
async def test_model_driven_inventory(brain, fake_llama, monkeypatch):
    from unittest.mock import AsyncMock
    from agent import intent
    monkeypatch.setattr(intent,"assess",AsyncMock(return_value="addons"))
    fake_llama.script.extend([{"tool_calls":[{"id":"list","type":"function",
        "function":{"name":"list_addons","arguments":"{}"}}]},"No add-ons installed."])
    await brain.process("What plug-ins do I have?")
    names = {t["function"]["name"] for t in fake_llama.requests[0]["tools"]}
    assert "list_addons" in names and "run_shell" not in names
    assert any(m["role"]=="tool" for m in fake_llama.requests[-1]["messages"])


def test_addon_integrity():
    addons.record("example/name","b"*40,"SKILL.md","original","Reference")
    r,=addons.catalog()
    path=addons.root()/(r["id"]+".json")
    path.write_text(path.read_text().replace("original","changed"))
    with pytest.raises(ValueError):
        addons.change("enable",r["id"],r["hash"])


@pytest.mark.asyncio
async def test_denied_install_ends_turn(brain, fake_llama, monkeypatch):
    from unittest.mock import AsyncMock
    from agent import intent
    monkeypatch.setattr(intent,"assess",AsyncMock(return_value="addons"))
    deny=AsyncMock(return_value=False)
    monkeypatch.setattr("skills.registry.approve",deny)
    fake_llama.script.append({"tool_calls":[{"id":"install","type":"function","function":{
        "name":"install_addon","arguments":json.dumps({"url":"https://github.com/example/sample"})}}]})
    answer=await brain.process("Please install this GitHub add-on")
    assert "cancelled" in answer.lower()
    deny.assert_awaited_once()
    assert len(fake_llama.requests)==1 and not addons.catalog()
