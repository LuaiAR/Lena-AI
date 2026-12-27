import asyncio
import json
import subprocess
from unittest.mock import AsyncMock, Mock

import pytest
from mobile import desktop


def test_opt_in_and_private_only(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("LENA_MOBILE_AUTOSTART", raising=False)
    root = desktop.profile()
    assert desktop.spawn() is None
    root.mkdir()
    config = root / "autostart.json"
    for host, phone in [("0.0.0.0","10.0.0.3"), ("10.0.0.2","8.8.8.8"), ("10.0.0.2","10.0.0.3")]:
        config.write_text(json.dumps(dict(host=host, phone=phone)), encoding="utf-8")
        with pytest.raises(ValueError):
            desktop.paired_endpoint(root)
    (root / "10.0.0.2.dpapi").touch()
    assert desktop.paired_endpoint(root) == ("10.0.0.2", "10.0.0.3")
    launch = Mock()
    monkeypatch.setattr(subprocess, "Popen", launch)
    desktop.spawn()
    assert launch.call_args.kwargs["stdin"] == subprocess.PIPE
    assert launch.call_args.kwargs["env"]["HF_HUB_OFFLINE"] == "1"
    monkeypatch.setenv("LENA_MOBILE_AUTOSTART","0")
    assert desktop.spawn() is None


@pytest.mark.asyncio
async def test_stop_closes_only_owned_child(monkeypatch):
    child = Mock()
    child.poll.return_value = None
    monkeypatch.setattr(desktop, "spawn", lambda: child)
    stop = asyncio.Event()
    asyncio.get_running_loop().call_later(.05, stop.set)
    await asyncio.wait_for(desktop.maintain(stop), 2)
    child.stdin.close.assert_called_once()
    child.terminate.assert_not_called()


@pytest.mark.asyncio
async def test_bad_config_is_nonfatal(monkeypatch):
    monkeypatch.setattr(desktop, "spawn", Mock(side_effect=ValueError()))
    await desktop.maintain(asyncio.Event())


@pytest.mark.asyncio
async def test_retry_late_network_and_restrict_peer(monkeypatch, tmp_path):
    from mobile import gateway
    from mobile.routes import Routes
    stopped = asyncio.get_running_loop().create_future()
    monkeypatch.setattr(gateway, "tls", lambda *a: ("tls", "pin"))
    seen = []
    server = AsyncMock()
    async def bind(gw, host, port, ctx):
        seen.append((host, port, ctx))
        assert isinstance(gw.handle, Routes) and gw.handle.fast_voice
        assert gw.pending is None
        if len(seen) == 1:
            raise OSError()
        ws = AsyncMock()
        ws.remote_address = ("10.0.0.9", 1234)
        await gw.serve(ws)
        ws.close.assert_awaited_once_with(1008)
        stopped.set_result(None)
        return server
    monkeypatch.setattr(gateway, "listen", bind)
    monkeypatch.setattr(asyncio, "wait", AsyncMock())
    await desktop.serve(tmp_path, "10.0.0.2", "10.0.0.3", stopped)
    assert seen == [("10.0.0.2", 9443, "tls")] * 2
    server.__aexit__.assert_awaited_once()
