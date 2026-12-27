"""Short-lived loopback vision worker. No persisted screenshots or inherited API keys."""
import os
import secrets
import socket
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

import httpx


def paths():
    root = Path(__file__).resolve().parents[2]
    models = Path(os.getenv("LENA_MODELS") or root/"Models")/"vision"
    server = Path(os.getenv("LENA_LLAMA_SERVER") or Path(root.anchor)/"Tools/llama.cpp/llama-server.exe")
    return server, models/"Qwen3.5-2B-Q4_K_M.gguf", models/"mmproj-F16.gguf"


def installed():
    return (os.environ.get("LENA_VISION","").lower() not in ("0","no","off","false")
            and all(p.is_file() for p in paths()))


@contextmanager
def worker():
    from openai import OpenAI
    import psutil
    server, model, proj = paths()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    key = secrets.token_hex(32)
    env = {k:v for k,v in os.environ.items() if k.upper() in
           {"SYSTEMROOT","WINDIR","TEMP","TMP","PATH","USERPROFILE","LOCALAPPDATA"}}
    proc = subprocess.Popen([str(server),"-m",str(model),"--mmproj",str(proj),
        "--host","127.0.0.1","--port",str(port),"--api-key",key,"--alias","lena-vision",
        "-ngl","0","--no-mmproj-offload","--image-max-tokens","1024","--parallel","1",
        "--reasoning","off","--jinja","-c","4096","-t","6"],env=env,
        creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),
        stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        owner = psutil.Process(proc.pid)
        with httpx.Client(trust_env=False,timeout=2) as client:
            for _ in range(160):
                if proc.poll() is not None:
                    raise RuntimeError("Vision worker exited")
                try:
                    result = client.get(base+"/props",headers={"Authorization":"Bearer "+key})
                    if result.status_code==200 and result.json().get("modalities",{}).get("vision") is True:
                        if any(c.status=="LISTEN" and c.laddr.port==port for c in owner.net_connections("tcp")):
                            break
                except httpx.HTTPError:
                    pass
                time.sleep(.2)
            else:
                raise RuntimeError("Vision worker unavailable")
        with OpenAI(base_url=base+"/v1",api_key=key,max_retries=0,
                    http_client=httpx.Client(timeout=100,trust_env=False,follow_redirects=False)) as api:
            yield api
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def status(registry):
    skill = registry.get_skill("vision") if registry else None
    if not skill or not skill.is_enabled():
        return "Unavailable"
    return "Qwen3.5 2B · on demand" if getattr(skill,"managed",False) else "Configured local vision"


async def recognize(image):
    from winsdk.windows.media.ocr import OcrEngine
    from winsdk.windows.graphics.imaging import BitmapDecoder
    from winsdk.windows.storage.streams import InMemoryRandomAccessStream, DataWriter
    import io
    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        return ""
    data = io.BytesIO()
    image.save(data,format="PNG")
    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream)
    writer.write_bytes(data.getvalue())
    await writer.store_async()
    writer.detach_stream()
    stream.seek(0)
    decoder = await BitmapDecoder.create_async(stream)
    bitmap = await decoder.get_software_bitmap_async()
    try:
        result = await engine.recognize_async(bitmap)
        return result.text[:2500]
    finally:
        bitmap.close()
        stream.close()
