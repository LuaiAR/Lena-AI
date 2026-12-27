"""Opt-in TLS gateway. Never proxies desktop bridge commands."""

import asyncio
import base64
import hashlib
import ipaddress
import json
import secrets
import ssl
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import websockets
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

ALLOWED = {
    "chat",
    "shared_brain",
    "autonomy",
    "review_posts",
    "tasks",
    "sync",
    "voice",
    "device",
    "memory",
    "drafts",
    "alerts",
    "upload",
    "analyze",
    "projects",
    "receive",
    "model_status",
}
NETS = [
    ipaddress.ip_network(s)
    for s in (
        "127.0.0.0/8",
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "100.64.0.0/10",
    )
]
ACCESS_REFUSED = 4001


class PairingPaused(ValueError):
    """Temporary suspension keeps the phone key available for later use."""


class AccessDenied(ValueError):
    """Pairing, device registration or access was refused by the desktop."""


def private(host):
    ip = ipaddress.IPv4Address(host)
    if not any(ip in n for n in NETS):
        raise ValueError("Private address required")
    return str(ip)


def tls(folder, host):
    import win32crypt

    host = private(host)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (host + ".dpapi")
    if not path.exists():
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Lena Mobile")])
        now = datetime.now(UTC)
        cert = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(days=365))
            .add_extension(
                x509.SubjectAlternativeName(
                    [x509.IPAddress(ipaddress.ip_address(host))]
                ),
                critical=False,
            )
            .sign(key, hashes.SHA256())
        )
        pem = cert.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        with path.open("xb") as f:
            f.write(
                win32crypt.CryptProtectData(pem, "Lena Mobile", None, None, None, 1)
            )
    pem = win32crypt.CryptUnprotectData(path.read_bytes(), None, None, None, 1)[1]
    cert = x509.load_pem_x509_certificate(pem)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        file = Path(tmp) / "server.pem"
        file.write_bytes(pem)
        ctx.load_cert_chain(file)
    return ctx, base64.b64encode(cert.public_bytes(serialization.Encoding.DER)).decode(
        "ascii"
    )


class History(list):
    audio = None


def atomic_write(path, data):
    tmp = path.with_suffix("." + secrets.token_hex(8) + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


class Gateway:
    def __init__(self, folder, handle, ttl=1800):
        self.folder = folder
        self.handle = handle
        self.ttl = ttl
        self.pending = None
        self.sessions = {}
        self.lock = asyncio.Lock()
        self.suspended = False
        self.connections = 0
        self.attempts = []

    def invite(self, scopes):
        if not scopes or not scopes <= ALLOWED or self.suspended:
            raise ValueError("Invalid scope")
        token = secrets.token_urlsafe(24)
        self.pending = (token, time.monotonic() + 120, sorted(scopes))
        return token

    def audit(self, device, event):
        with (self.folder / "audit.jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps([int(time.time()), device, event]) + "\n")

    def activity(self, device):
        path = self.folder / "audit.jsonl"
        if not path.exists():
            return []
        with path.open("rb") as log:
            log.seek(max(0, log.seek(0, 2) - 32768))
            lines = log.read().splitlines()
        rows = []
        for line in reversed(lines):
            try:
                stamp, owner, event = json.loads(line)
            except (TypeError, ValueError):
                continue
            if owner == device and event in ALLOWED | {"connected", "revoked"}:
                rows.append({"time": stamp, "operation": event})
                if len(rows) == 10:
                    break
        return rows

    def register(self, device, token):
        path = self.folder / (device + ".json")
        if token:
            grant = self.pending
            if (
                not grant
                or time.monotonic() >= grant[1]
                or not secrets.compare_digest(token, grant[0])
            ):
                raise AccessDenied("Pair denied")
            self.pending = None
            with path.open("x", encoding="utf-8") as f:
                json.dump(grant[2], f)
        if not path.is_file():
            raise AccessDenied("Not paired")
        saved=json.loads(path.read_text(encoding="utf-8"))
        if saved=={"paused":True}:
            raise PairingPaused()
        if not isinstance(saved,list):
            raise AccessDenied("Invalid permissions")
        scopes = set(saved) & ALLOWED
        if not scopes:
            raise AccessDenied("No access")
        return scopes

    async def revoke(self, device=None):
        async with self.lock:
            self.pending = None
            if device is None:
                self.suspended = True
            else:
                if len(device) != 64 or not all(
                    c in "0123456789abcdef" for c in device
                ):
                    raise ValueError("Invalid device")
                await asyncio.to_thread(
                    (self.folder / (device + ".json")).write_text,
                    "[]",
                    encoding="utf-8",
                )
                await asyncio.to_thread(
                    (self.folder / (device + ".vault")).unlink, missing_ok=True
                )
            targets = [
                s for s, d in self.sessions.items() if device is None or d == device
            ]
            for s in targets:
                self.sessions.pop(s, None)
        await asyncio.gather(
            *(s.close(ACCESS_REFUSED, "Access revoked") for s in targets)
        )

    async def serve(self, ws):
        now = time.monotonic()
        self.attempts = [t for t in self.attempts if t > now - 60]
        if self.suspended or self.connections >= 8 or len(self.attempts) >= 30:
            await ws.close(1013)
            return
        self.attempts.append(now)
        self.connections += 1
        try:
            challenge = secrets.token_urlsafe(32)
            await ws.send(json.dumps({"challenge": challenge}))
            auth = json.loads(await asyncio.wait_for(ws.recv(), 10))
            raw = base64.b64decode(auth["key"], validate=True)
            key = serialization.load_der_public_key(raw)
            if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(
                key.curve, ec.SECP256R1
            ):
                raise TypeError()
            key.verify(
                base64.b64decode(auth["signature"], validate=True),
                challenge.encode(),
                ec.ECDSA(hashes.SHA256()),
            )
            device = hashlib.sha256(raw).hexdigest()
            async with self.lock:
                if self.suspended:
                    raise ValueError()
                scopes = await asyncio.to_thread(
                    self.register, device, auth.get("invite")
                )
                if not scopes:
                    raise ValueError()
                self.sessions[ws] = device
            await asyncio.to_thread(self.audit, device, "connected")
            ready = {"ready": sorted(scopes), "device": device}
            shared = {"shared_brain", "sync"} <= scopes and getattr(self.handle, "brain", None) is not None
            if shared:
                ready["sharedBrain"] = True
            if "analyze" in scopes:
                from .jobs import status

                ready["jobs"] = await asyncio.to_thread(status, self.folder, device)
            if getattr(self,"tailnet",None):
                ready["tailnet"] = self.tailnet
            await ws.send(json.dumps(ready))
            history = History()
            history.shared = shared
            history.sync = "sync" in scopes
            async with asyncio.timeout(self.ttl):
                seq = 0
                while ws in self.sessions:
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=3)
                    except asyncio.TimeoutError:
                        raw = None
                    # Refresh the whole session on any permission change, including
                    # sync and memory flags cached at authentication time.
                    current = await asyncio.to_thread(self.register, device, "")
                    if current != scopes:
                        await ws.close(1012, "Permissions changed")
                        break
                    if raw is None:
                        continue
                    req = json.loads(raw)
                    seq += 1
                    op = req["op"]
                    if (
                        op == "revoke_self"
                        and type(req.get("seq")) is int
                        and req["seq"] == seq
                        and ws in self.sessions
                    ):
                        await self.revoke(device)
                        await asyncio.to_thread(self.audit, device, "revoked")
                        break
                    if (
                        type(req.get("seq")) is not int
                        or req["seq"] != seq
                        or op == "shared_brain"
                        or op not in scopes
                        or ws not in self.sessions
                    ):
                        raise ValueError()
                    await asyncio.to_thread(self.audit, device, op)
                    if ws not in self.sessions:
                        break

                    async def send(reply, seq=seq):
                        if ws in self.sessions:
                            await ws.send(
                                json.dumps({"seq": seq, **reply}, allow_nan=False)
                            )

                    try:
                        use_brain = shared and op in ("chat", "voice")
                        async with asyncio.timeout(240 if use_brain else 60):
                            if op == "device":
                                await send(
                                    {
                                        "panel": {
                                            "connected_devices": len(
                                                set(self.sessions.values())
                                            ),
                                            "activity": await asyncio.to_thread(
                                                self.activity, device
                                            ),
                                        }
                                    }
                                )
                            request = self.handle(
                                device, op, req.get("body"), history, send
                            )
                            if op in ("chat", "voice", "drafts"):
                                if use_brain:
                                    async def watch():
                                        while ws in self.sessions:
                                            await asyncio.sleep(.5)
                                            try:
                                                if await asyncio.to_thread(self.register, device, "") == scopes:
                                                    continue
                                            except (ValueError, OSError):
                                                pass
                                            return
                                    await until_disconnect(ws, request, watch())
                                else:
                                    await until_disconnect(ws, request)
                            else:
                                await request
                    except Exception:  # noqa: BLE001 - omit payloads and private exception details
                        await send({"error": "Request unavailable"})
        except PairingPaused:
            await ws.close(1012, "Phone access paused")
        except AccessDenied:
            await ws.close(ACCESS_REFUSED, "Access required")
        except (
            InvalidSignature,
            ValueError,
            KeyError,
            AttributeError,
            TypeError,
            OSError,
            TimeoutError,
            websockets.ConnectionClosed,
        ):
            await ws.close(1008, "Session ended")
        finally:
            self.connections -= 1
            self.sessions.pop(ws, None)


async def until_disconnect(ws, request, guard=None):
    work = asyncio.create_task(request)
    closed = asyncio.create_task(ws.wait_closed())
    tasks = [work, closed]
    if guard is not None:
        tasks.append(asyncio.create_task(guard))
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        if work.done():
            await work
        elif not closed.done():
            work.cancel()
            await ws.close(1012, "Permissions changed")
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def listen(gateway, host, port, ctx):
    if not ctx:
        raise ValueError("TLS required")
    return await websockets.serve(
        gateway.serve,
        private(host),
        port,
        ssl=ctx,
        origins=[None],
        compression=None,
        max_size=65536,
        max_queue=4,
        ping_interval=20,
        ping_timeout=10,
        close_timeout=3,
    )
