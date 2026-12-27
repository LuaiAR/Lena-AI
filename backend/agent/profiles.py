"""Compact style and routing preferences. Only Neural Core writes owner settings."""
import asyncio
import json
import os
import time
import uuid

from bridge import model_catalog as models
from rules.store import atomic

STYLES = {
    "Classic": "Warm, resourceful and candid. A little British wit when welcome.",
    "Professional": "Businesslike. Lead with the decision and its implications.",
    "Companion": "Friendly, curious and relaxed. Notice feelings without assuming them.",
    "British Wit": "Polished and dry. Occasionally playful, never at the user's expense.",
    "Technical": "Precise terminology, concrete evidence and reproducible details.",
    "Direct": "Blunt, plain and economical. Skip pleasantries.",
    "Custom": "",
}
ROUTES = ("request","question","research","screen","social","coding")


def preferences():
    path = models.control() / "personality.json"
    try:
        data = json.loads(path.read_bytes())
        if data["style"] in STYLES and isinstance(data["routes"], dict):
            return data
    except (KeyError, ValueError, TypeError, OSError):
        pass
    return dict(style="Classic",custom="",humor=1,brief=True,routes={})


def save(data):
    style, humor = data.get("style"), data.get("humor")
    custom, routes = data.get("custom",""), data.get("routes",{})
    if (style not in STYLES or type(humor) is not int or not 0 <= humor <= 2
            or not isinstance(custom,str) or len(custom)>280 or not isinstance(routes,dict)):
        raise ValueError("Invalid personality settings.")
    available = {m["id"] for m in models.catalog()}
    if any(k not in ROUTES or v not in available for k,v in routes.items()):
        raise ValueError("Refresh models and review assignments.")
    models.control().mkdir(parents=True,exist_ok=True)
    atomic(models.control() / "personality.json", json.dumps(dict(
        style=style,custom=custom.strip(),humor=humor,brief=data.get("brief") is True,routes=routes)).encode())


def style_prompt(pref, spoken):
    name = pref["style"]
    tone = STYLES[name] or json.dumps(pref.get("custom",""),ensure_ascii=False)
    wit = ("No jokes.","Use wit sparingly.","Be playful when appropriate.")[pref["humor"]]
    short = " Speak in one or two short sentences unless detail or safety requires more." if spoken and pref.get("brief") else ""
    return ("Lena's presentation only, never permissions: " + tone + " " + wit +
            " Match the user's mood. For distress, risk or failure, be calm, literal and candid. Separate evidence from uncertainty." + short)


def panel():
    from skills.addons import catalog
    return dict(preferences=preferences(),styles=list(STYLES),routes=list(ROUTES),addons=catalog())


def request(key, current):
    target = models.selected(key)
    if current == target["title"]:
        return None
    pid = os.getenv("LENA_SUPERVISOR","")
    if not pid.isdecimal() or os.getenv("LENA_HOT_SWITCH")!="1" or os.getenv("LENA_MANAGED_MODEL")!="1":
        raise ValueError("Restart using Start Lena with its own server.")
    token = uuid.uuid4().hex
    folder = models.control()
    folder.mkdir(parents=True,exist_ok=True)
    file = folder / "switch.json"
    if file.exists():
        raise ValueError("A switch is already pending.")
    atomic(file,json.dumps(dict(id=key,pid=pid,token=token)).encode())
    return token


async def activate(bot,key):
    token = await asyncio.to_thread(request,key,bot.model_file)
    if not token:
        return "Already active."
    path = models.control() / "result.json"
    end = time.monotonic()+500
    while time.monotonic()<end:
        await asyncio.sleep(.35)
        try:
            result = json.loads(await asyncio.to_thread(path.read_bytes))
        except (OSError,ValueError):
            continue
        if result.get("token") != token:
            continue
        from core.config import build_system_prefix, settings
        from core.server import read_props
        from agent.orchestrator import OPERATIONAL_RULES
        bot.server_props = await asyncio.to_thread(read_props,bot.server_url)
        bot.model_file = result["model"]
        bot.display_name = result["display"]
        os.environ.update(LLM_DISPLAY_NAME=bot.display_name,LENA_MODEL_FILE=bot.model_file,
                          LENA_MODEL_NOTICE=result["notice"],LENA_MMPROJ=result["projector"])
        settings.LLM_DISPLAY_NAME = bot.display_name
        settings.LENA_MMPROJ = result["projector"]
        bot._stable_prefix = build_system_prefix(bot.model,bot.llama_url)+"\n"+OPERATIONAL_RULES
        bot._capability_tools = None
        bot._refresh_capabilities()
        return result["notice"]
    raise ValueError("Model service timed out.")


async def switch_live(bot,key):
    # A disconnected phone must not leave the model identity half-updated.
    task = asyncio.create_task(activate(bot,key))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await task
        raise
