"""Opt-in desktop companion. A private pipe ties the listener to this backend."""
import asyncio
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

from loguru import logger


def profile():
    if os.environ.get("LOCALAPPDATA") and os.getenv("LENA_MOBILE_AUTOSTART", "1") != "0":
        return Path(os.environ["LOCALAPPDATA"]) / "LenaMobile"
    return None


def paired_endpoint(root):
    from .gateway import private

    if not root or not (root / "autostart.json").is_file():
        return None
    config = json.loads((root / "autostart.json").read_text(encoding="utf-8-sig"))
    host, phone = private(config["host"]), private(config["phone"])
    if not (root / (host + ".dpapi")).is_file():
        raise ValueError("Pair the phone before enabling automatic startup")
    return host, phone


def spawn():
    if not paired_endpoint(profile()):
        return None
    return subprocess.Popen(
        [sys.executable, "-B", "-m", "mobile.desktop"],
        cwd=Path(__file__).resolve().parents[1],
        env=dict(os.environ, HF_HUB_OFFLINE="1", PYTHONUTF8="1"),
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def close(child):
    child.stdin.close()
    try:
        child.wait(timeout=6)
    except subprocess.TimeoutExpired:
        child.terminate()
        child.wait(timeout=3)


async def maintain(stop, brain=None):
    """The desktop stays usable even if the network or gateway fails."""
    try:
        for attempt in range(3):
            if stop.is_set():
                return
            if brain is not None:
                root = profile()
                pair = await asyncio.to_thread(paired_endpoint, root)
                if not pair:
                    return
                stopped = asyncio.create_task(stop.wait())
                try:
                    await serve(root, *pair, stopped, brain)
                    return
                except Exception as exc:
                    logger.warning("Shared phone gateway stopped ({})", type(exc).__name__)
                    await asyncio.sleep(1)
                finally:
                    stopped.cancel()
                continue
            child = await asyncio.to_thread(spawn)
            if child is None:
                return
            try:
                while child.poll() is None:
                    try:
                        await asyncio.wait_for(stop.wait(), 3)
                        return
                    except TimeoutError:
                        pass
            finally:
                await asyncio.to_thread(close, child)
            logger.warning("Mobile gateway exited early (attempt {})", attempt + 1)
    except Exception as exc:  # noqa: BLE001 - optional gateway failures must leave desktop running
        logger.warning("Mobile auto-start unavailable ({})", type(exc).__name__)


def tailnet_pair(root):
    from ipaddress import IPv4Address, IPv4Network

    path = root / "tailnet.json"
    if not path.is_file():
        return None
    config = json.loads(path.read_text(encoding="utf-8-sig"))
    pair = (config["host"], config["phone"])
    network = IPv4Network("100.64.0.0/10")
    if pair[0] == pair[1] or not all(isinstance(ip,str) and IPv4Address(ip) in network for ip in pair):
        raise ValueError("Expected distinct Tailscale addresses")
    return pair


async def serve(root, host, phone, stopped, brain=None):
    from core.config import build_system_prefix, settings

    from .gateway import Gateway, listen, tls
    from .routes import Routes

    allowed = {host: phone}

    class PairedGateway(Gateway):
        async def serve(self, ws):
            if ws.remote_address[0] != allowed.get(ws.local_address[0]):
                await ws.close(1008)
                return
            await super().serve(ws)

    ctx, _ = await asyncio.to_thread(tls, root, host)
    routes = Routes(root, settings.DATA_DIR,
                    build_system_prefix("lena-brain", "http://127.0.0.1:8080/v1"),
                    fast_voice=True)
    routes.brain = brain
    gateway = PairedGateway(root, routes)
    endpoints = [(host,ctx)]
    try:
        pair = await asyncio.to_thread(tailnet_pair,root)
        if pair and pair[0] != host:
            remote, device = pair
            remote_ctx,pin = await asyncio.to_thread(tls,root,remote)
            allowed[remote] = device
            gateway.tailnet = remote + "|" + pin
            endpoints.append((remote,remote_ctx))
    except (OSError,ValueError,TypeError,KeyError):
        logger.warning("Invalid optional Tailscale configuration")

    async def bind(address,context):
        while not stopped.done():
            try:
                server = await listen(gateway,address,9443,context)
            except OSError:
                await asyncio.wait([stopped],timeout=10)
                continue
            async with server:
                await asyncio.shield(stopped)
            return

    listeners = [asyncio.create_task(bind(*endpoint)) for endpoint in endpoints]
    try:
        await asyncio.gather(*listeners)
    finally:
        for listener in listeners:
            listener.cancel()
        await asyncio.gather(*listeners, return_exceptions=True)
        await gateway.revoke()


def wait_parent():
    if sys.platform != "win32":
        sys.stdin.buffer.read(1)
        return
    # A blocking Windows stdin read can deadlock native library imports.
    import msvcrt
    import time

    import pywintypes
    import win32pipe

    handle = msvcrt.get_osfhandle(sys.stdin.fileno())
    try:
        while not win32pipe.PeekNamedPipe(handle, 0)[1]:
            time.sleep(0.25)
    except pywintypes.error:
        # A closed or invalid parent pipe must stop the listener.
        return


async def main():
    root = profile()
    host, phone = paired_endpoint(root)
    # EOF also arrives on an unexpected parent exit. No interactive commands
    # or pairing invitations are accepted from this pipe.
    loop = asyncio.get_running_loop()
    stopped = loop.create_future()

    def parent():
        try:
            wait_parent()
        finally:
            if not loop.is_closed():
                loop.call_soon_threadsafe(stopped.set_result, None)

    threading.Thread(target=parent, daemon=True).start()
    await serve(root, host, phone, stopped)


if __name__ == "__main__":
    logger.remove()
    asyncio.run(main())
