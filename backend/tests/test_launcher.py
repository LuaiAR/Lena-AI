import uuid
from unittest.mock import AsyncMock

import pytest

from mobile.gateway import History
from mobile.launcher import launch_request
from mobile.routes import Routes


@pytest.mark.parametrize("words", ["Open Xapp", "Open X-app", "Open X", "Hey Lena, open the X app.", "Could you please open Twitter on my phone?", "افتحي تطبيق إكس"])
def test_x(words):
    assert launch_request(words) == {"kind": "launchApp", "app": "X"}


@pytest.mark.parametrize("words", ["Don't open X", "How do I open X?", "open X and publish", "open com.twitter.android", "open https://x.com", "open X and pay", "open X on my PC"])
def test_not_a_launch(words):
    assert launch_request(words) is None


@pytest.mark.parametrize(("request_text", "name"), [
    ("Open Calculator", "Calculator"), ("Open the Calculator app", "Calculator"), ("Launch Google Maps", "Google Maps"),
    ("Hey Lena, open Samsung Notes app", "Samsung Notes"),
    ("Open My Files", "My Files"), ("Open Disney+", "Disney+"),
    ("افتح تطبيق الحاسبة", "الحاسبة"), ("Open Booking.com", "Booking.com"),
])
def test_installed(request_text, name):
    assert launch_request(request_text) == {"kind": "launchApp", "app": name}


@pytest.mark.parametrize("phrase", ["Start a timer for five minutes", "Open my tasks",
                                    "Start a call", "Open Maps and send a message"])
def test_preserve_tools(phrase):
    assert launch_request(phrase) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("op", ["voice", "chat"])
async def test_dispatch(op, tmp_path, monkeypatch):
    assess = AsyncMock(return_value="launch")
    monkeypatch.setattr("agent.intent.assess", assess)
    decide = AsyncMock(side_effect=AssertionError)
    monkeypatch.setattr("mobile.decision.decide", decide)
    routes = Routes(tmp_path, tmp_path, "")
    routes.decode = lambda _: "Open X app"
    history = History()
    history.audio = bytearray(800)
    ticket = str(uuid.uuid4())
    send = AsyncMock()
    body = dict(phoneAction=ticket, text="Open X app", pcm="", end=True)
    await routes("device", op, body, history, send)
    assert send.await_args_list[-2].args[0] == {
        "phoneAction": ticket, "command": {"kind": "launchApp", "app": "X"}
    }
    decide.assert_not_awaited()
    assess.assert_awaited_once_with("Open X app")
