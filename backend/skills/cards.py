"""Declarative cards. Model output is display data, never code or a URL."""
import asyncio
import json
import re
import shutil
import threading
import uuid
from datetime import datetime

import httpx
import psutil
from core.config import settings
from rules.store import atomic
from .approval import approve

LOCK = threading.RLock()
COLORS = ["violet","mint","blue","amber"]
SOURCES = ["cpu","ram","disk","clock","model","open_tasks","completed_tasks","notes"]
KINDS = ["metrics","checklist","counters","note"]
SCHEMA = dict(type="object",additionalProperties=False,
    required=["title","kind","accent","items"],properties=dict(
        title=dict(type="string"),kind=dict(type="string",enum=KINDS),
        accent=dict(type="string",enum=COLORS),items=dict(type="array",items=dict(type="string"))))
PROMPT = ("Design one concise dashboard card matching the request and its language. "
          "Metrics items must be exact source identifiers from " + ", ".join(SOURCES) +
          ". For checklists use actions. Counters start at zero. Use only short unit labels like Glasses or Steps, never made-up amounts or goals. Notes contain short factual lines. "
          "Use 1 to 6 unique items, at most 110 characters each. Title at most 48 characters. "
          "For unavailable live data use manual trackers, explicitly titled Manual. No invented values, markup, commands or URLs.")


def folder():
    return settings.DATA_DIR / "neural_cards"


def validate(spec):
    if not isinstance(spec,dict) or set(spec)!=set(SCHEMA["required"]):
        raise ValueError("Incomplete card design.")
    if spec["kind"] not in KINDS or spec["accent"] not in COLORS:
        raise ValueError("Unsupported card component.")
    items=spec["items"]
    if not isinstance(items,list) or not 1<=len(items)<=6:
        raise ValueError("Cards need one to six rows.")
    for value in [spec["title"],*items]:
        if (not isinstance(value,str) or not value.strip() or len(value)>110 or
                re.search(r"[<>\x00-\x1f]|://|javascript:|data:",value,re.I)):
            raise ValueError("Only short plain text is allowed.")
    if len(spec["title"])>48 or len(set(items))!=len(items):
        raise ValueError("Use a short title and unique rows.")
    if spec["kind"]=="metrics" and any(s not in SOURCES for s in items):
        raise ValueError("Unknown metric.")
    return spec


def read():
    try:
        return json.loads((folder()/"deck.json").read_bytes())
    except FileNotFoundError:
        return []


def write(deck):
    folder().mkdir(parents=True,exist_ok=True)
    atomic(folder()/"deck.json",json.dumps(deck,ensure_ascii=False).encode())


def register(spec):
    validate(spec)
    with LOCK:
        deck=read()
        if len(deck)>=24 or any(c["title"].casefold()==spec["title"].casefold() for c in deck):
            raise ValueError("The card title already exists or the 24-card limit was reached.")
        deck.append(dict(spec,id=uuid.uuid4().hex,enabled=True,wide=False,values=[0]*len(spec["items"])))
        write(deck)


def update(key,action,index=None):
    with LOCK:
        deck=read()
        card=next((c for c in deck if c["id"]==key),None)
        if not card:
            raise ValueError("Refresh the card list.")
        if action=="remove":
            deck.remove(card)
        elif action in ("enabled","wide"):
            card[action]=not card[action]
        elif card["enabled"] and type(index) is int and 0<=index<len(card["values"]):
            old=card["values"][index]
            if card["kind"]=="checklist" and action=="check":
                card["values"][index]=1-old
            elif card["kind"]=="counters" and action in ("plus","minus"):
                card["values"][index]=max(0,min(999999,old+(1 if action=="plus" else -1)))
            else:
                raise ValueError("Invalid control.")
        else:
            raise ValueError("Unsupported action.")
        write(deck)


def panel(bot,phone=False):
    with LOCK:
        deck=read()
    if not deck:
        return []
    def tasks(done):
        store=getattr(bot,"tasks",None)
        if not store:
            return "—"
        with store.lock:
            return str(sum((row.get("status")=="done")==done and row.get("status")!="cancelled" for row in store.rows))
    def disk():
        info=shutil.disk_usage(settings.BASE_DIR)
        return f"{100*info.used/info.total:.0f}%"
    providers=dict(cpu=lambda:f"{psutil.cpu_percent():.0f}%",ram=lambda:f"{psutil.virtual_memory().percent:.0f}%",
                   disk=disk,clock=lambda:datetime.now().strftime("%H:%M"),model=lambda:bot.display_name,
                   open_tasks=lambda:tasks(False),completed_tasks=lambda:tasks(True),notes=lambda:str(bot.long_memory.count()))
    cache={}
    rows=[]
    for card in deck:
        if phone and not card["enabled"]:
            continue
        if card["enabled"] and card["kind"]=="metrics":
            for name in card["items"]:
                if name not in cache:
                    try:
                        cache[name]=providers[name]()
                    except (OSError,AttributeError,KeyError):
                        cache[name]="—"
            card["values"]=[cache[name] for name in card["items"]]
        if phone:
            from mobile.library import shareable
            if not shareable(card["title"],*card["items"]):
                continue
        rows.append(card)
    return rows


async def design(brief):
    from agent.intent import endpoint
    if not isinstance(brief,str) or not 1<=len(brief.strip())<=700:
        raise ValueError("Describe one card in up to 700 characters.")
    payload=dict(model=settings.LLM_MODEL,stream=False,temperature=.15,max_tokens=360,
                 chat_template_kwargs={"enable_thinking":False},
                 messages=[dict(role="system",content=PROMPT),dict(role="user",content=brief)],
                 response_format=dict(type="json_schema",json_schema=dict(name="dashboard_card",strict=True,schema=SCHEMA)))
    async with httpx.AsyncClient(timeout=45,trust_env=False) as client:
        result=await client.post(endpoint(),json=payload)
        result.raise_for_status()
        spec=json.loads(result.json()["choices"][0]["message"]["content"])
        if (isinstance(spec,dict) and spec.get("kind")=="counters" and isinstance(spec.get("items"),list)
                and all(s in SOURCES for s in spec["items"])):
            spec["kind"]="metrics"
        return validate(spec)


async def propose(bot,brief,cancel=None,*,manifest=None):
    from agent.background import scheduled
    if scheduled.get():
        return "Request card creation in a foreground session."
    try:
        if manifest is None:
            spec=await design(brief)
            origin="Local model"
        else:
            if not isinstance(manifest,dict) or set(manifest)!={"version","card"} or type(manifest["version"]) is not int or manifest["version"]!=1:
                raise ValueError("Expected a version 1 Lena card.")
            spec=validate(manifest["card"])
            origin="Imported JSON"

        if cancel is not None and cancel.is_set():
            return "Cancelled."
        if not await approve(bot,"create_card",dict(spec,origin=origin,visibility="Neural Core and shared phones with Sync"),
                             warning="Add this display card to Neural Core? No scripts or external connections."):
            return "Card declined or timed out. Nothing saved."
        if cancel is not None and cancel.is_set():
            return "Cancelled."
        await asyncio.to_thread(register,spec)
        return "Created “"+spec["title"]+"” in Neural Core → Cards."
    except (httpx.HTTPError,OSError,TypeError,KeyError,IndexError,json.JSONDecodeError):
        return "The card design was unavailable. Nothing saved."
    except ValueError as exc:
        return "Card not saved. "+str(exc)[:150]
