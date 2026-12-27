"""Private, revision-checked draft queue. No publishing or billing client."""
import asyncio
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager

from loguru import logger
from agent import local_writer, missions
from core.config import settings

SITES = {
    "X": "https://x.com/compose/post",
    "Instagram": "https://www.instagram.com/",
    "Facebook": "https://www.facebook.com/",
    "TikTok": "https://www.tiktok.com/upload",
    "YouTube": "https://studio.youtube.com/",
    "Telegram": "https://web.telegram.org/",
    "WhatsApp": "https://web.whatsapp.com/",
}


@contextmanager
def transaction():
    folder = settings.DATA_DIR / "post_reviews"
    folder.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(folder / "plans.sqlite3", timeout=5)
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS plans (id TEXT PRIMARY KEY, body TEXT)")
            plans = {key: json.loads(body) for key, body in db.execute("SELECT * FROM plans")}
            before = {key: row["rev"] for key, row in plans.items()}
            yield plans
            for key in before.keys() - plans.keys():
                db.execute("DELETE FROM plans WHERE id=?", (key,))
            for key, row in plans.items():
                if before.get(key) != row["rev"]:
                    db.execute("INSERT OR REPLACE INTO plans VALUES (?,?)", (key, json.dumps(row)))
    finally:
        db.close()


def clean(value, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"Enter between 1 and {limit} characters.")
    if any(ord(c) < 32 and c != "\n" or c in "\u202a\u202b\u202c\u202d\u202e" for c in value):
        raise ValueError("Remove hidden control characters.")
    return value.strip()


def change(row, **values):
    row.update(rev=row["rev"] + 1, **values)


def request(body, phone=False):
    action = body.get("action")
    now = int(time.time())
    reply = {}
    if phone and action not in ("list", "edit", "retry", "reject", "approve"):
        raise ValueError("Manage plans in Neural Core.")
    with transaction() as plans:
        if action == "create":
            platform = body.get("platform")
            if platform not in SITES or len(plans) >= 6:
                raise ValueError("Choose a supported app and keep up to six plans.")
            count, interval = int(body["count"]), int(body["hours"])
            due = int(body.get("due") or now)
            if not (1 <= count <= 30 and 1 <= interval <= 720 and now-60 <= due <= now+31536000):
                raise ValueError("Use a future date, 1–30 drafts and 1–720 hours.")
            key = uuid.uuid4().hex
            plans[key] = dict(id=key, rev=1, account=clean(body.get("account"), 60),
                              platform=platform, topic=clean(body.get("topic"), 400),
                              hours=interval, left=count, due=due, state="scheduled",
                              text="", tip="", previous="", feedback="")
        elif action != "list":
            row = plans.get(body.get("id"))
            if not row or row["rev"] != body.get("rev"):
                raise ValueError("Draft changed. Refresh and review again.")
            state = row["state"]
            if action == "reject":
                del plans[row["id"]]
            elif action == "edit" and state == "review":
                change(row, text=clean(body.get("text"), 1200))
            elif action == "retry" and state in ("failed", "review"):
                change(row, state="scheduled", due=now, previous=row["text"] or row["previous"],
                       text="", tip="")
            elif action == "approve" and state == "review" and body.get("text") == row["text"]:
                if missions.paused():
                    raise ValueError("Resume background work in Owner Control before approval.")
                change(row, state="released")
                reply["handoff"] = {k: row[k] for k in ("platform", "account", "text")}
                reply["result"] = "Approved for manual sharing. No post or payment sent."
            elif action == "finish" and state == "released":
                if row["left"] == 1:
                    del plans[row["id"]]
                else:
                    feedback = body.get("feedback", "")
                    change(row, state="scheduled", due=now + row["hours"] * 3600,
                           previous=row["text"], feedback=clean(feedback, 300) if feedback.strip() else "",
                           left=row["left"] - 1, text="", tip="")
            elif action == "reopen" and state == "released":
                change(row, state="review")
            else:
                raise ValueError("Action unavailable. Refresh and review the current version.")
        reply["items"] = [{k: v for k, v in r.items() if k not in ("previous", "feedback")}
                          for r in sorted(plans.values(), key=lambda r: r["due"])]
    reply["platforms"] = list(SITES)
    reply["paused"] = missions.paused()
    return reply


def tick():
    now = int(time.time())
    if missions.paused() or not (settings.DATA_DIR / "post_reviews").is_dir():
        return
    with transaction() as plans:
        for row in sorted(plans.values(), key=lambda r: r["due"]):
            if row["state"] == "writing" and now - row["started"] > 180:
                change(row, state="failed", tip="Interrupted. Regenerate to retry.")
            if row["state"] == "scheduled" and row["due"] <= now:
                change(row, state="writing", started=now)
                break
        else:
            return
    try:
        result = local_writer.generate(
            'Create one original post and a practical growth experiment. Return JSON fields '
            '"text" (post only, under 1200 characters, under 260 for X) and "tip" '
            '(strategy and suggested metric under 300 characters). Use the brief language. '
            'Learn from owner feedback. Avoid repeating the previous draft. No invented statistics.',
            {k: row[k] for k in ("platform", "topic", "previous", "feedback")})
        update = dict(state="review", text=clean(result["text"], 1200), tip=clean(result["tip"], 300))
    except Exception:
        update = dict(state="failed", tip="Local model unavailable or invalid response. Regenerate.")
    with transaction() as plans:
        current = plans.get(row["id"])
        if current and current["rev"] == row["rev"]:
            if missions.paused():
                update = dict(state="scheduled")
            change(current, **update)


async def maintain(stop, bot):
    while not stop.is_set():
        try:
            if not bot._turn_lock.locked() and time.monotonic()-getattr(bot, "last_interaction", 0) > 15:
                await asyncio.to_thread(tick)
        except Exception as exc:
            logger.warning("Draft queue unavailable ({})", type(exc).__name__)
        try:
            await asyncio.wait_for(stop.wait(), 15)
        except asyncio.TimeoutError:
            pass
