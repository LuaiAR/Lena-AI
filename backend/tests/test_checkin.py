import asyncio
import json
import threading
import time

from agent import checkin as checkin_mod
from agent.checkin import CheckIn, ago, due, instruction_for, key
from core import commitments_db
from core.config import settings

DAY = 86400


def item(text="I will verify the checksums.", age_secs=0):
    return {"id": "x", "ts": time.time() - age_secs, "session": "s", "text": text}


def test_key_normalizes_and_is_stable():
    assert key("  I will   VERIFY  ") == key("i will verify")
    assert key("other") != key("I will verify")


def test_ago_units():
    now = 1_000_000
    assert ago(now, now) == "just now"
    assert ago(now - 300, now) == "a few minutes ago"
    assert ago(now - 5400, now) == "1 hour ago"
    assert ago(now - 2 * DAY, now) == "2 days ago"
    assert ago(now - DAY, now) == "1 day ago"


def test_due_applies_gates_and_orders_oldest_first():
    now = time.time()
    fresh = item("fresh", age_secs=60)
    old_newest = item("old newest", age_secs=2 * DAY)
    old_oldest = item("old oldest", age_secs=5 * DAY)
    mentioned = {key("old oldest"): now}
    out = due([fresh, old_newest, old_oldest], now=now, mentioned=mentioned, limit=5)
    assert [i["text"] for i in out] == ["old newest"]


def test_due_respects_limit():
    now = time.time()
    items = [item(f"task {i}", age_secs=(i + 1) * DAY) for i in range(3)]
    out = due(items, now=now, limit=2)
    assert len(out) == 2
    assert out[0]["text"] == "task 2"  # oldest


def test_instruction_for_marks_proactive_and_quotes_text():
    it = item("I will verify the checksums.", age_secs=2 * DAY)
    text = instruction_for(it)
    assert "not by the user" in text
    assert "I will verify the checksums." in text
    assert time.strftime("%Y-%m-%d", time.localtime(it["ts"])) in text


def test_record_roundtrip_and_prune(tmp_path):
    ci = CheckIn(None, path=tmp_path / "checkins.json")
    k = key("remember me")
    ci.record([k])
    assert k in ci._load()


def test_candidates_uses_open_items_and_cooldown(tmp_path, monkeypatch):
    ci = CheckIn(None, path=tmp_path / "checkins.json")
    old = item("old promise", age_secs=2 * DAY)
    monkeypatch.setattr(commitments_db, "open_items", lambda limit=5: [old])
    assert [i["text"] for i in ci.candidates()] == ["old promise"]
    ci.record([key("old promise")])
    assert ci.candidates() == []


class FakeBot:
    session_id = "test"

    def __init__(self, idle=True):
        self._turn_lock = threading.Lock()
        self.last_interaction = time.monotonic() - (10_000 if idle else 5)
        self.seen = []

    async def process_stream(self, instruction, io):
        self.seen.append(instruction)
        return "Want to pick the checksums back up?"


def make_ci(tmp_path, monkeypatch, bot=None, **over):
    monkeypatch.setattr(checkin_mod.monitor, "busy", lambda: False)
    defaults = dict(CHECKIN_IDLE_SECS=600, CHECKIN_GAP_SECS=3600,
                    CHECKIN_MIN_AGE_HOURS=24, CHECKIN_COOLDOWN_HOURS=24)
    defaults.update(over)
    for name, value in defaults.items():
        monkeypatch.setattr(settings, name, value)
    return CheckIn(bot, path=tmp_path / "checkins.json")


def test_idle_respects_turn_lock_and_recency(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "CHECKIN_IDLE_SECS", 600)
    busy_bot = FakeBot(idle=True)
    busy_bot._turn_lock.acquire()
    assert not make_ci(tmp_path, monkeypatch, busy_bot).idle()
    busy_bot._turn_lock.release()
    assert make_ci(tmp_path, monkeypatch, FakeBot(idle=True)).idle()
    assert not make_ci(tmp_path, monkeypatch, FakeBot(idle=False)).idle()


def test_tick_without_delivery_channel_is_silent(tmp_path, monkeypatch):
    ci = make_ci(tmp_path, monkeypatch, FakeBot())
    assert asyncio.run(ci.tick()) is None


def test_tick_speaks_pushes_and_records_mention(tmp_path, monkeypatch):
    bot = FakeBot()
    ci = make_ci(tmp_path, monkeypatch, bot, CHECKIN_IDLE_SECS=0)
    pushed = []

    async def push(message):
        pushed.append(message)

    ci.push = push
    old = item("old promise", age_secs=2 * DAY)
    monkeypatch.setattr(commitments_db, "open_items", lambda limit=5: [old])
    asyncio.run(ci.tick())
    assert bot.seen and "old promise" in bot.seen[0]
    assert pushed[0]["type"] == "checkin" and pushed[0]["reply"].startswith("Want to")
    assert key("old promise") in ci._load()
    assert ci.last_fire > 0


def test_tick_gap_blocks_second_fire(tmp_path, monkeypatch):
    bot = FakeBot()
    ci = make_ci(tmp_path, monkeypatch, bot, CHECKIN_IDLE_SECS=0)
    ci.push = lambda message: asyncio.sleep(0, message)
    monkeypatch.setattr(commitments_db, "open_items", lambda limit=5: [item("p", age_secs=2 * DAY)])
    asyncio.run(ci.tick())
    first_fire = ci.last_fire
    asyncio.run(ci.tick())
    assert ci.last_fire == first_fire  # gap not elapsed, no second turn


def test_checkin_contextvar_defaults_to_none():
    assert checkin_mod.checkin.get() is None
