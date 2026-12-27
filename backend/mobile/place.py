"""Short-lived location speech and place search, separate from model history."""

import re
import time

QUESTION = "Are you looking for a specific place? I can help you find one nearby."
FAILURES = {
    "denied": "I don't have permission to get your location.",
    "disabled": "Your phone's location service is turned off.",
    "unavailable": "I couldn't get a location from your phone right now.",
    "missing": "I couldn't get a recent location.",
    "unnamed": "I found your position, but I couldn't identify the street or area.",
}


def location_line(body):
    status = body.get("status")
    if status in FAILURES:
        return FAILURES[status] + " " + QUESTION
    label = body.get("area")
    if status not in ("fresh", "cached") or not isinstance(label, str):
        raise ValueError()
    label = " ".join(label.split())
    if not 1 <= len(label) <= 140 or any(char in label for char in "<>{}[]"):
        raise ValueError()
    if re.search(r"-?\d+\.\d+\s*,\s*-?\d+\.\d+", label):
        raise ValueError()
    prefix = (
        "Your last known location was near " if status == "cached" else "You're near "
    )
    return prefix + label.rstrip(".") + ". " + QUESTION


def begin(history, ticket):
    history.location = (ticket, time.monotonic() + 60)
    history.search_until = 0


def consume(history, body):
    ticket, expiry = getattr(history, "location", (None, 0))
    if not ticket or ticket != body.get("locationSpeech") or time.monotonic() >= expiry:
        raise ValueError()
    history.location = (None, 0)
    return location_line(body)
