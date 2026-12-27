"""Explicit device-local project checklists from approved plain text uploads."""

import hashlib
import json
import re
import time
from threading import Lock

from .gateway import atomic_write

_guard = Lock()


def extract(text):
    tasks = []
    for line in text.splitlines():
        match = re.fullmatch(r"\s*[-*] \[([ xX])\] (.+)", line)
        if match:
            title = match[2].strip()
            if not title or len(title) > 180 or len(tasks) >= 64:
                raise ValueError()
            tasks.append((title, match[1] != " "))
    if not tasks:
        raise ValueError()
    return tasks


def project(folder, device, body):
    import win32crypt

    if not re.fullmatch("[a-f0-9]{64}", device):
        raise ValueError()
    inbox = folder / "exchange" / device / "inbox"
    with _guard:
        if body == {"action": "list"}:
            return {
                "projects": [
                    p.stem
                    for p in inbox.glob("*.progress")
                    if re.fullmatch("[a-f0-9]{64}", p.stem)
                ][:32]
            }
        ticket = body["ticket"]
        if not re.fullmatch("[a-f0-9]{64}", ticket):
            raise ValueError()
        source = inbox / ticket
        raw = win32crypt.CryptUnprotectData(source.read_bytes(), None, None, None, 1)[1]
        if len(raw) > 24000 or hashlib.sha256(raw).hexdigest() != ticket:
            raise ValueError()
        tasks = extract(raw.decode("utf-8"))
        path = source.with_suffix(".progress")
        exists = path.exists()
        if exists:
            state = json.loads(
                win32crypt.CryptUnprotectData(path.read_bytes(), None, None, None, 1)[1]
            )
            if state["ticket"] != ticket or state["device"] != device:
                raise ValueError()
        else:
            state = {
                "ticket": ticket,
                "device": device,
                "done": [v for _, v in tasks],
                "revision": 0,
            }
        action = body["action"]
        write = not exists
        if action == "set":
            i = body["index"]
            if (
                not exists
                or type(i) is not int
                or not 0 <= i < len(tasks)
                or type(body["done"]) is not bool
                or type(body["revision"]) is not int
            ):
                raise ValueError()
            if state["revision"] != body["revision"]:
                return {
                    "conflict": True,
                    "ticket": ticket,
                    "message": "Reload this checklist before changing progress.",
                }
            if state["done"][i] != body["done"]:
                state["done"][i] = body["done"]
                state["revision"] += 1
                write = True
        elif action != "open":
            raise ValueError()
        if write:
            state["updated"] = int(time.time())
            atomic_write(
                path,
                win32crypt.CryptProtectData(
                    json.dumps(state).encode(), "Lena checklist", None, None, None, 1
                ),
            )
        remaining = [i for i, d in enumerate(state["done"]) if not d]
        return {
            "ticket": ticket,
            "revision": state["revision"],
            "updated": state["updated"],
            "completed": len(tasks) - len(remaining),
            "total": len(tasks),
            "next": remaining[0] if remaining else -1,
            "items": [
                {"title": title, "done": state["done"][i]}
                for i, (title, _) in enumerate(tasks)
            ],
        }
