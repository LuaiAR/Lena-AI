import asyncio
import base64
import json
import ssl

import pytest
import websockets
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from mobile.gateway import Gateway, listen, private, tls


@pytest.mark.parametrize(
    "address", ["0.0.0.0", "8.8.8.8", "169.254.1.1", "localhost", "::"]
)
def test_mobile_private(address):
    with pytest.raises(ValueError):
        private(address)


@pytest.mark.asyncio
async def test_mobile_gateway(tmp_path):
    seen = []

    async def handle(device, op, body, history, send):
        seen.append(op)
        await send({"ok": True, "shared": history.shared})

    g = Gateway(tmp_path, handle)
    host = "127.0.0.1"
    ctx, pin = await asyncio.to_thread(tls, tmp_path, host)
    assert (await asyncio.to_thread(tls, tmp_path, host))[1] == pin
    server = await listen(g, host, 0, ctx)
    client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    import win32crypt

    pem = win32crypt.CryptUnprotectData(
        (tmp_path / "127.0.0.1.dpapi").read_bytes(), None, None, None, 1
    )[1]
    client.load_verify_locations(cadata=pem.split(b"-----BEGIN PRIVATE")[0].decode())
    uri = f"wss://{host}:{server.sockets[0].getsockname()[1]}"
    key = ec.generate_private_key(ec.SECP256R1())
    token = g.invite({"chat"})

    async def connect(invite="", k=key):
        ws = await websockets.connect(uri, ssl=client, proxy=None)
        challenge = json.loads(await ws.recv())["challenge"]
        public = k.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        sig = k.sign(challenge.encode(), ec.ECDSA(hashes.SHA256()))
        await ws.send(
            json.dumps(
                {
                    "key": base64.b64encode(public).decode(),
                    "signature": base64.b64encode(sig).decode(),
                    "invite": invite,
                }
            )
        )
        return ws, json.loads(await ws.recv())

    async with server:
        ws, result = await connect(token)
        with pytest.raises(websockets.ConnectionClosed) as refused:
            await connect(token, ec.generate_private_key(ec.SECP256R1()))
        assert refused.value.code == 4001
        await ws.send('{"op":"chat","seq":1}')
        assert json.loads(await ws.recv())["ok"]
        await ws.send('{"op":"chat","seq":1}')
        with pytest.raises(websockets.ConnectionClosed) as closed:
            await ws.recv()
        assert closed.value.code == 1008
        ws, _ = await connect()
        await ws.send('{"op":"quant.control","seq":1}')
        with pytest.raises(websockets.ConnectionClosed) as closed:
            await ws.recv()
        assert closed.value.code == 1008
        ws, _ = await connect()
        await ws.send('{"op":"social","body":{"action":"list"},"seq":1}')
        with pytest.raises(websockets.ConnectionClosed) as closed:
            await ws.recv()
        assert closed.value.code == 1008
        g.ttl = 0.1
        ws, _ = await connect()
        with pytest.raises(websockets.ConnectionClosed) as closed:
            await asyncio.wait_for(ws.recv(), 2)
        assert closed.value.code == 1008
        g.ttl = 60
        ws, _ = await connect()
        await g.revoke(result["device"])
        with pytest.raises(websockets.ConnectionClosed) as refused:
            await ws.recv()
        assert refused.value.code == 4001
        with pytest.raises(websockets.ConnectionClosed) as refused:
            await connect()
        assert refused.value.code == 4001
        other = ec.generate_private_key(ec.SECP256R1())
        one, info = await connect(g.invite({"device", "analyze"}), other)
        assert info["jobs"] == []
        two, _ = await connect(k=other)
        await one.send('{"op":"revoke_self","seq":1}')
        for socket in (one, two):
            with pytest.raises(websockets.ConnectionClosed) as refused:
                await asyncio.wait_for(socket.recv(), 2)
            assert refused.value.code == 4001
        with pytest.raises(websockets.ConnectionClosed) as refused:
            await connect(k=other)
        assert refused.value.code == 4001
        assert seen == ["chat"] and token not in (tmp_path / "audit.jsonl").read_text(
            encoding="utf-8"
        )

        # Removing voice or sync invalidates the entire authenticated session.
        k2=ec.generate_private_key(ec.SECP256R1())
        extra,initial=await connect(g.invite({"chat","voice","sync"}),k2)
        access=tmp_path/(initial["device"]+".json")
        access.write_text('["chat"]')
        await extra.send('{"op":"voice","seq":1}')
        with pytest.raises(websockets.ConnectionClosed) as closed:
            await asyncio.wait_for(extra.recv(),2)
        assert closed.value.code==1012
        extra,info=await connect("",k2)
        assert info["ready"]==["chat"]
        access.write_text('{"paused":true}')
        with pytest.raises(websockets.ConnectionClosed) as closed:
            await asyncio.wait_for(extra.recv(),5)
        assert closed.value.code==1012
        access.write_text('["voice"]')
        extra,info=await connect("",k2)
        assert info["ready"]==["voice"]
        await extra.close()

        # A client cannot opt itself into desktop tools. Both owner grants are required.
        handle.brain = object()
        for grants, expected in [
            (["chat", "sync"], False), (["chat", "shared_brain"], False),
            (["chat", "sync", "shared_brain"], True)
        ]:
            access.write_text(json.dumps(grants), encoding="utf8")
            extra, info = await connect("", k2)
            assert info.get("sharedBrain", False) is expected
            await extra.send('{"seq":1,"op":"chat","body":{"sharedBrain":true}}')
            assert json.loads(await extra.recv())["shared"] is expected
            await extra.close()
