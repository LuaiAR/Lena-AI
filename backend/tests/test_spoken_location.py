import uuid
from unittest.mock import AsyncMock, Mock

import pytest
from mobile.gateway import History
from mobile.place import QUESTION, begin, consume, location_line
from mobile.routes import Routes


@pytest.mark.asyncio
@pytest.mark.parametrize("voice", [True, False])
async def test_spoken_location_and_nearby_search(tmp_path, voice, monkeypatch):
    decisions = AsyncMock(
        side_effect=[
            {"kind": "locate"},
            {"kind": "ask"},
            {"kind": "mapSearch", "query": "a coffee shop"},
        ]
    )
    monkeypatch.setattr("mobile.decision.decide", decisions)
    server = Routes(tmp_path, tmp_path, "")
    server.decode = Mock(return_value="Where am I?")
    server.warm_models = Mock()
    server.speech = Mock(return_value=(b"pcm", 24000))
    send = AsyncMock()
    history = History()
    history.sync = True
    ticket = str(uuid.uuid4())
    body = {
        "phoneAction": ticket,
        "spokenLocation": True,
        "text": "Where am I?",
        "pcm": "AAA=",
        "start": True,
        "end": True,
    }
    await server("test", "voice" if voice else "chat", body, history, send)
    assert send.await_args.args[0]["command"] == {
        "kind": "locate",
        "locationSpeech": ticket,
    }
    data = {
        "locationSpeech": ticket,
        "status": "fresh",
        "area": "Example Street, Sample City",
    }
    await server("test", "voice", data, history, send)
    server.speech.assert_called_once_with(
        "You're near Example Street, Sample City. " + QUESTION
    )
    assert send.await_args_list[-2].args[0]["audio"]
    assert send.await_args.args[0] == {"done": True, "placeQuestion": True}
    assert "Sample City" not in str(send.await_args_list)
    with pytest.raises(ValueError):
        await server("test", "voice", data, history, send)
    for reply in ("yes", "find a coffee shop"):
        body.update(text=reply, phoneAction=str(uuid.uuid4()), placeReply=True)
        server.decode.return_value = reply
        await server("test", "voice" if voice else "chat", body, history, send)
    assert send.await_args_list[-2].args[0]["command"] == {
        "kind": "mapSearch",
        "query": "a coffee shop",
    }
    assert [call.args[1] for call in decisions.await_args_list] == [False, True, True]
    assert history.search_until == 0
    assert not history and not list(tmp_path.iterdir())


def test_freshness_and_privacy():
    h = History()
    begin(h, "first")
    with pytest.raises(ValueError):
        consume(
            h, {"locationSpeech": "different", "area": "Example", "status": "fresh"}
        )
    h.location = ("first", 0)
    with pytest.raises(ValueError):
        consume(h, {"locationSpeech": "first", "area": "Example", "status": "fresh"})
    assert "last known" in location_line({"status": "cached", "area": "Sample City"})
    for status in ("missing", "disabled", "denied", "unavailable", "unnamed"):
        assert location_line({"status": status}).endswith(QUESTION)
    for invalid in ("", "12.345, 67.891", "<voice>", "x" * 141):
        with pytest.raises(ValueError):
            location_line({"area": invalid, "status": "fresh"})


def test_model_choice_bounded_by_phone_and_user():
    from mobile.phone_actions import checked

    def choose(intent, query=""):
        return checked({"intent": intent, "query": query}, "Find a coffee shop", True)

    assert choose("mapSearch", "coffee shop") == {
        "kind": "mapSearch",
        "query": "coffee shop",
    }
    assert choose("mapSearch", "some other shop") is None
    assert choose("chat") is None
    assert choose("phone") is None
    assert choose("unknown") is None
    assert choose("clarify") == {"kind": "ask"}
    assert choose("decline") == {"kind": "stop"}
