import asyncio
import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from mobile import desktop, gateway


@pytest.mark.parametrize(
    "host,phone",
    [
        ("0.0.0.0", "100.64.0.1"),
        ("100.64.0.1", "100.64.0.1"),
        ("100.64.0.1", "192.168.1.3"),
        ("100.128.0.1", "100.64.0.2"),
        ("100.64.0.1", "8.8.8.8"),
    ],
)
def test_restrict_tailnet(tmp_path, host, phone):
    assert desktop.tailnet_pair(tmp_path) is None
    (tmp_path / "tailnet.json").write_text(
        json.dumps({"host": host, "phone": phone}), encoding="utf8"
    )
    with pytest.raises(ValueError):
        desktop.tailnet_pair(tmp_path)


@pytest.mark.asyncio
async def test_interface_scoping(tmp_path, monkeypatch):
    host, phone = "100.64.0.1", "100.64.0.2"
    lan, paired = "192.168.1.2", "192.168.1.3"
    (tmp_path / "tailnet.json").write_text(
        json.dumps({"host": host, "phone": phone}), encoding="utf8"
    )
    seen = {}
    stop = asyncio.get_running_loop().create_future()

    async def listen(instance, addr, port, ctx):
        seen[addr] = instance
        assert port == 9443 and ctx == addr
        if len(seen) == 2:
            stop.set_result(None)
        return MagicMock()

    monkeypatch.setattr(gateway, "tls", lambda root, addr: (addr, "pin"))
    monkeypatch.setattr(gateway, "listen", listen)
    monkeypatch.setattr(gateway.Gateway, "serve", AsyncMock())
    monkeypatch.setattr(gateway.Gateway, "revoke", AsyncMock())
    monkeypatch.setattr("mobile.routes.Routes", MagicMock())
    await asyncio.wait_for(desktop.serve(tmp_path, lan, paired, stop), 3)
    assert seen[lan] is seen[host]
    assert seen[lan].tailnet == host + "|pin"
    for local, remote, allowed in [
        (lan, paired, True),
        (host, phone, True),
        (host, paired, False),
        (lan, phone, False),
    ]:
        ws = MagicMock(
            local_address=(local, 9443),
            remote_address=(remote, 1234),
            close=AsyncMock(),
        )
        await seen[local].serve(ws)
        assert ws.close.called is not allowed
    assert gateway.Gateway.serve.await_count == 2
