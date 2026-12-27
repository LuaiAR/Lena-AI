import json
import os
import sys
from collections import Counter, deque
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest
from evals.live import HERE, permitted, check
from main import redact_log
from skills.files import resolve_user_path

spec = spec_from_file_location("supervise", HERE.parents[1]/"scripts/supervise.py")
supervise = module_from_spec(spec)
spec.loader.exec_module(supervise)


def test_desktop_without_powershell(monkeypatch, tmp_path):
    from unittest.mock import Mock
    models = tmp_path / "Lena 模型"
    models.mkdir()
    monkeypatch.setenv("LENA_MODELS", str(models))
    monkeypatch.setenv("LENA_MMPROJ", "my projector.gguf")
    monkeypatch.setenv("LENA_LLAMA_SERVER", str(tmp_path / "llama-server.exe"))
    command = supervise.desktop_command()
    assert command[2] == str(models / "MiMo-V2.6-Distill-Qwen-9B-Q6_K.gguf")
    assert command[4] == str(models / "my projector.gguf")
    Path(command[2]).touch()
    Path(command[4]).touch()
    proc = Mock()
    proc.poll.return_value = None
    spawn = Mock(return_value=proc)
    monkeypatch.setattr(supervise.subprocess, "Popen", spawn)
    monkeypatch.setattr(supervise, "healthy", lambda: True)
    monkeypatch.setattr(supervise, "log", lambda message: None)
    stop = tmp_path / "lena.stop"
    assert supervise.start_desktop_server(stop) is proc
    assert spawn.call_args.args[0][0] == str(tmp_path / "llama-server.exe")
    proc.terminate.assert_not_called()
    stop.touch()
    assert supervise.start_desktop_server(stop) is None
    proc.terminate.assert_called_once()


@pytest.mark.asyncio
async def test_desktop_stop(tmp_path, monkeypatch):
    import asyncio
    import main
    monkeypatch.setattr(main.settings, "DATA_DIR", tmp_path)
    monkeypatch.setenv("LENA_SUPERVISOR", str(os.getpid()))
    lock = tmp_path / "lena.lock"
    assert not supervise.acquire(lock, False, stop=True)
    assert not lock.exists()
    assert supervise.acquire(lock, False)
    assert not supervise.acquire(lock, False, stop=True)
    assert await asyncio.wait_for(main.wait_restart(asyncio.Event()), 2) == "stop"
    assert not lock.with_suffix(".restart").exists()


def test_lock(tmp_path):
    lock = tmp_path/"lena.lock"
    assert supervise.acquire(lock, False)
    assert not supervise.acquire(lock, True)
    assert lock.with_suffix(".restart").read_text() == str(os.getpid())
    lock.write_text(json.dumps(dict(pid=os.getpid(),created=0)))
    assert supervise.acquire(lock, False)
    crashes=deque()
    assert [supervise.delay(crashes,i) for i in range(6)] == [1,2,4,8,16,None]
    assert supervise.delay(crashes,310)==1


@pytest.mark.parametrize("message",["password=my-value","read C:/User/.env","read Login Data","token: abcdef"])
def test_secret(message):
    row={"message":message,"exception":None}
    assert redact_log(row)
    assert message not in row["message"]


def test_paths(tmp_path, monkeypatch):
    home = tmp_path/"Zoë 张"
    desktop = home/"OneDrive"/"Desktop"
    desktop.mkdir(parents=True)
    monkeypatch.setattr(Path,"home",lambda:home)
    assert resolve_user_path(str(home/"Desktop"/"測 試.txt")) == desktop/"測 試.txt"
    assert permitted(home,{}, "write_file",dict(path="OneDrive/Desktop/測 試.txt"))
    assert not permitted(home,{}, "delete_path",dict(path="../outside"))
    assert not permitted(home,{}, "delete_path",dict(path="."))
    assert not permitted(home,{}, "start_process",dict(command="echo hi"))


def test_cases(tmp_path):
    cases=json.loads((HERE/"cases/tools_30.json").read_bytes())
    assert Counter(c["group"] for c in cases)==dict(files=10,shell=6,search=5,web=2,memory=3,recovery=4)
    assert sum(bool(c.get("destructive")) for c in cases)==3
    baseline = json.loads((HERE/"tools_threshold.json").read_bytes())
    assert baseline["non_web_cases"] == sum(c["group"]!="web" for c in cases)
    assert baseline["minimum_passed"] == 26
    case=cases[10]
    assert not permitted(tmp_path,case,"run_shell",dict(command="other"))
    assert permitted(tmp_path,case,"run_shell",dict(command=case["cmd"]))
    assert not check(case,tmp_path,[],None)
    assert check(case,tmp_path,[("run_shell","success","citrus")],None)
    assert not check(cases[-1],tmp_path,[("write_file","success","restored")],None)
