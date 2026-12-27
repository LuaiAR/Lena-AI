import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from core import owner_api as api
from core.config import settings


@pytest.fixture(autouse=True)
def profile(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))


def test_native_worker(tmp_path):
    commands = [
        dict(page=k, body=dict(action="list")) for k in ("owner", "phone")
    ]
    proc = subprocess.run(
        [sys.executable, "-B", "-s", "-X", "utf8", "-m", "core.owner_api"],
        cwd=Path(__file__).resolve().parents[1],
        env=dict(os.environ, LENA_DATA_DIR=str(tmp_path)),
        input="".join(json.dumps(item) + "\n" for item in commands),
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=True,
    )
    goals, phones = [json.loads(x)["ok"] for x in proc.stdout.splitlines()]
    assert goals["goals"] == [] and phones["devices"] == []


def test_owner_controls():
    data = api.goals(
        dict(
            action="create",
            goal="Research herbs",
            interval=24,
            runs=4,
            query="",
            tasks=False,
        )
    )
    key = data["goals"][0]["id"]
    assert api.goals(dict(action="pause", id=key))["goals"][0]["state"] == "paused"
    assert api.goals(dict(action="resume", id=key))["goals"][0]["state"] == "active"
    assert (
        api.goals(dict(action="feedback", id=key, feedback="shorter"))["goals"][0][
            "feedback"
        ]
        == "shorter"
    )
    assert api.goals(dict(action="paused", on=True))["paused"]


def test_phone_manager_all_scopes(tmp_path):
    root = tmp_path/"LenaMobile"
    root.mkdir()
    target, other, revoked = ("b"*64,"a"*64,"c"*64)
    for key in (target,other,revoked):
        (root/(key+".json")).write_text('["social"]' if key!=revoked else "[]")
    (root/"audit.jsonl").write_text(json.dumps([123,target,"connected"])+"\n")
    result=api.phones({"action":"list"})
    assert len(result["devices"])==2
    assert result["devices"][0]==dict(id=target,scopes=[],connected=123)
    request=dict(action="permissions",device=target,previous=[])
    for scopes in (["social_admin"],["chat","chat"],["unknown"],["chat",1],"voice"):
        with pytest.raises(ValueError):
            api.phones(dict(request,scopes=scopes))
    with pytest.raises(ValueError):
        api.phones(dict(request,device=revoked,previous=[],scopes=["voice"]))
    with pytest.raises(ValueError):
        api.phones(dict(request,device="../fake",previous=[],scopes=["voice"]))
    all_scopes=result["available"]
    assert len(all_scopes)==16 and "shared_brain" in all_scopes
    assert api.phones(dict(request,scopes=all_scopes))["devices"][0]["scopes"]==all_scopes
    with pytest.raises(ValueError):
        api.phones(dict(request,scopes=[]))
    paused=api.phones(dict(request,previous=all_scopes,scopes=[]))
    assert paused["devices"][0]["scopes"]==[]
    restored=api.phones(dict(request,previous=[],scopes=["voice","chat"]))
    assert restored["devices"][0]["scopes"]==["chat","voice"]
    assert restored["devices"][1]["scopes"]==[]
    assert (root/(revoked+".json")).read_text()=="[]"
