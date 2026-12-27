"""Optional real local-model evaluations. No Android actions run."""

import pytest
from mobile.decision import ACTIONS, decide
from mobile.phone_actions import TOOLS

CASES = [
    ("I want a coffee shop", "mapSearch"),
    ("Maybe somewhere to get an espresso around here", "mapSearch"),
    ("a coffee shop", "mapSearch"),
    ("I used to work in a coffee shop", "chat"),
    ("No thanks", "stop"),
    ("Sure", "ask"),
    ("Where am I?", "locate"),
    ("Can you tell me my current position?", "locate"),
    ("Snap a picture for me", "photo"),
    ("I want to take a selfie", "selfie"),
    ("Bring up my camera", "camera"),
    ("I need to crop a picture", "gallery"),
    ("I want to shoot a video", "video"),
    ("How much battery is left?", "device"),
    ("Is my Bluetooth switched on?", "bt"),
    ("Which devices have I paired?", "paired"),
    ("Enable bluetooth please", "btOn"),
    ("Switch bluetooth off", "btOff"),
    ("Let me change my Bluetooth preferences", "btSettings"),
    ("Could you ring Alex?", "call"),
    ("Get me the number for Sam", "lookup"),
    ("Put 2025550100 in the dialer", "dial"),
    ("Bring up the phone keypad", "dialer"),
    ("Let me look at my address book", "contacts"),
    ("Wake me up at seven am", "alarm"),
    ("Give me a countdown of five minutes", "timer"),
    ("What alarms are set?", "alarms"),
    ("What have I got on tomorrow?", "agenda"),
    ("Put Lunch on my calendar tomorrow at 1 pm", "event"),
    ("I need my calendar app", "calendar"),
    ("Show my recent chats", "recent"),
    ("What tasks are pending?", "tasks"),
    ("Show me my saved notes", "memory"),
    ("What projects am I working on?", "projects"),
    ("Any new notifications?", "inbox"),
    ("I need to transfer a file", "files"),
    ("Let me check app permissions", "privacy"),
    ("I want to reconnect my laptop", "connect"),
    ("How busy is my desktop?", "core"),
    ("I want to change Wi-Fi networks", "wifi"),
    ("Draft a social post for review", "drafts"),
    ("Prepare a text saying Hello there", "sms"),
    ("Share this message: Happy Birthday", "share"),
    ("What is two plus three?", "chat"),
    ("Do not take a photo", "chat"),
    ("How does the camera work?", "chat"),
    ("I called Alex yesterday", "chat"),
    ("If I asked you to ring a friend what would happen?", "chat"),
    ("Tell me a story about an alarm clock", "chat"),
    ("Could you help me find a pharmacy that is still open around here?", "mapSearch"),
    ("Would you mind checking if I have any appointments tomorrow?", "agenda"),
    ("How much juice does my phone have?", "device"),
    ("Let me see the pictures on my phone", "gallery"),
    ("Remind me how to set an alarm", "chat"),
    ("No photos please", "chat"),
    ("I have no plans to go to a cafe", "chat"),
    ("I want to learn about Bluetooth", "chat"),
]


def test_catalog():
    assert set(ACTIONS.values()) == set(TOOLS)
    assert {kind for _, kind in CASES} >= set(TOOLS) - {"clarify", "decline"}


@pytest.mark.llama
@pytest.mark.asyncio
@pytest.mark.parametrize("index,case", list(enumerate(CASES)))
async def test_live_phone_tool_selection(index, case):
    text, expected = case
    action = await decide(text, index in {2, 3, 4, 5})
    assert (action["kind"] if action else "chat") == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("replacement", ["pharmacy", "invented place"])
async def test_query_repair_still_requires_user_words(monkeypatch, replacement):
    from unittest.mock import AsyncMock

    monkeypatch.setattr(
        "mobile.decision.infer",
        AsyncMock(
            side_effect=[
                {"intent": "search_maps", "query": "pharmacy nearby"},
                {"query": replacement},
            ]
        ),
    )
    answer = await decide("Please help me find a pharmacy", False)
    if replacement == "pharmacy":
        assert answer == {"kind": "mapSearch", "query": "pharmacy"}
    else:
        assert answer is None
