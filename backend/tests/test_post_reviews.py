import asyncio
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import AsyncMock

import pytest

from agent import post_reviews as queue
from core import owner_api
from mobile.routes import Routes


@pytest.fixture(autouse=True)
def profile(tmp_path, monkeypatch):
    monkeypatch.setattr(queue.settings, "DATA_DIR", tmp_path)
    monkeypatch.setattr(queue.local_writer, "generate",
                        lambda prompt, facts: {"text": "One post", "tip": "Compare replies"})


def plan(**extra):
    data = dict(action="create", platform="X", account="@example", topic="Basil",
                count=2, hours=12)
    return queue.request({**data, **extra})["items"][0]


def current():
    return queue.request({"action": "list"})["items"][0]


def command(row, action, **extra):
    return dict(id=row["id"], rev=row["rev"], action=action, **extra)


def test_manual_cycle(monkeypatch):
    import webbrowser
    urls = []
    monkeypatch.setattr(webbrowser, "open", lambda url: urls.append(url) or True)
    plan()
    queue.tick()
    item = current()
    assert item["state"] == "review"
    with pytest.raises(ValueError):
        owner_api.assistant(command(item, "open"))
    queue.request(command(item, "edit", text="Edited"))
    with pytest.raises(ValueError):
        queue.request(command(item, "approve", text=item["text"]))
    approved = queue.request(command(current(), "approve", text="Edited"))
    assert approved["handoff"]["text"] == "Edited" and not urls
    assert "handoff" not in queue.request({"action": "list"})
    owner_api.assistant(command(current(), "open"))
    assert urls == ["https://x.com/compose/post"]
    queue.request(command(current(), "finish", feedback="More replies"))
    queue.tick()
    assert current()["state"] == "scheduled" and current()["left"] == 1


@pytest.mark.parametrize("action", ["post", "publish", "spend", "open", "finish", "create"])
def test_no_remote_publication(action):
    with pytest.raises(ValueError):
        queue.request({"action": action}, True)


def test_simultaneous_approval():
    plan()
    queue.tick()
    req = command(current(), "approve", text="One post")
    def approve(phone):
        try:
            return "handoff" in queue.request(req, phone)
        except ValueError:
            return False
    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(approve, [True, False])) == 1


def test_cancel_during_generation(monkeypatch):
    plan()
    def generate(*args):
        queue.request(command(current(), "reject"))
        return {"text": "Too late", "tip": "None"}
    monkeypatch.setattr(queue.local_writer, "generate", generate)
    queue.tick()
    assert queue.request({"action": "list"})["items"] == []


def test_pause_and_fail_closed(monkeypatch):
    plan()
    monkeypatch.setenv("LENA_EXTERNAL", "1")
    monkeypatch.setattr(queue.local_writer, "generate", lambda *a: {})
    queue.tick()
    assert current()["state"] == "failed"
    queue.request(command(current(), "retry"))
    monkeypatch.setattr(queue.missions, "paused", lambda: True)
    queue.tick()
    assert current()["state"] == "scheduled"


@pytest.mark.asyncio
async def test_phone(tmp_path):
    plan()
    queue.tick()
    routes = Routes(tmp_path, tmp_path, "")
    send = AsyncMock()
    for copy in ("wrong", "One post"):
        await routes("phone", "review_posts", command(current(), "approve", text=copy), [], send)
        result = send.call_args.args[0]["assistant"]
        assert ("handoff" in result) == (copy == "One post")
