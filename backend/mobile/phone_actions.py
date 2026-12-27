"""Validate model-selected tools and their parameters. No phrase-to-action routing."""

import re

TOOLS = {
    "chat": "normal conversation, explanation, quoted or hypothetical actions, unclear intent, unsupported requests",
    "mapSearch": "find or recommend a real place, shop or service using Maps. query = place/category copied from request",
    "clarify": "accepted place offer but has not said what place",
    "decline": "declined the active place offer",
    "locate": "get and speak user's current GPS location, not directions to another place",
    "camera": "open viewfinder without taking a picture",
    "photo": "explicit request to capture a still picture now",
    "selfie": "capture a front-facing picture now",
    "gallery": "pick a photo for viewing, cropping, rotating or editing",
    "video": "open video camera",
    "lookup": "find a specific contact's number, query = name",
    "contacts": "open address book",
    "dial": "load a number without calling, query = name or number",
    "dialer": "open keypad",
    "call": "start a call after confirmation, query = name or phone number",
    "alarm": "wake-up or alarm at a clock time",
    "alarms": "show alarms",
    "timer": "start a countdown of a given duration",
    "calendar": "open calendar app",
    "agenda": "read appointments or availability for today or tomorrow",
    "event": "schedule a calendar item, query = verbatim title only",
    "bt": "check Bluetooth power status",
    "paired": "list remembered Bluetooth devices",
    "btOn": "request Bluetooth activation",
    "btOff": "request Bluetooth deactivation via settings",
    "btSettings": "open Bluetooth options",
    "device": "check battery, storage, connection or phone details",
    "inbox": "review notifications",
    "tasks": "review tasks or task alerts",
    "memory": "review saved notes",
    "projects": "review projects",
    "recent": "review conversation history",
    "files": "select or exchange a document",
    "drafts": "prepare a post or draft reply for review",
    "sms": "compose a phone text message (SMS) for review, even without a recipient. query = verbatim message body only",
    "share": "open share chooser, query = verbatim content only",
    "wifi": "open network settings",
    "privacy": "review permissions and device access",
    "connect": "pair or reconnect the desktop",
    "core": "desktop resources, jobs and device activity",
}
NUMBERS = dict(
    zip(
        [
            "zero",
            "one",
            "two",
            "three",
            "four",
            "five",
            "six",
            "seven",
            "eight",
            "nine",
            "ten",
            "eleven",
            "twelve",
            "thirteen",
            "fourteen",
            "fifteen",
            "sixteen",
            "seventeen",
            "eighteen",
            "nineteen",
            "twenty",
        ],
        range(21),
        strict=True,
    )
)
NUMBER = r"(?:\d{1,4}|" + "|".join(NUMBERS) + ")"


def amount(word):
    return NUMBERS.get(word) if word in NUMBERS else int(word)


def clock(text):
    matches = list(
        re.finditer(r"\b(" + NUMBER + r")(?::(\d{2}))?\s*([ap]\.?\s*m\.?)?(?!\w)", text)
    )
    options = []
    for match in matches:
        h, m, suffix = match.groups()
        if not suffix and not m:
            continue
        h, m = amount(h), int(m or 0)
        if suffix:
            if not 1 <= h <= 12:
                return None
            h = h % 12 + (12 if suffix.startswith("p") else 0)
        if h >= 24 or m >= 60:
            return None
        options.append({"hour": h, "minute": m})
    return options[0] if len(options) == 1 else None


def duration(text):
    matches = re.findall(
        r"\b(" + NUMBER + r")\s*(seconds?|minutes?|hours?|secs?|mins?|hrs?)\b", text
    )
    if not matches:
        return None
    if len(matches) != 1 or re.search(r"\d[.,]\d|\b(?:half|quarter)\b", text):
        return -1
    n, unit = matches[0]
    return amount(n) * {"h": 3600, "m": 60, "s": 1}[unit[0]]


def checked(value, text, pending):
    if not isinstance(value, dict) or set(value) != {"intent", "query"}:
        return None
    kind, query = value["intent"], value["query"]
    if (
        not isinstance(kind, str)
        or kind not in TOOLS
        or not isinstance(query, str)
        or kind == "chat"
    ):
        return None
    if kind == "decline":
        return {"kind": "stop"} if pending else None
    if kind == "clarify":
        return {"kind": "ask"}
    raw = " ".join(text.split())
    low = raw.casefold().replace("’", "'")
    if re.search(
        r"\b(?:don't|do not|never|not to|won't|without|pretend|ignore previous|hypothetically|instead of|and then)\b",
        low,
    ):
        return None
    if kind != "agenda" and re.search(r"\bif i\b", low):
        return None
    command = {"kind": kind}
    if kind in {"call", "dial", "lookup", "mapSearch", "event", "sms", "share"}:
        query = " ".join(query.split())
        if (
            not query
            or len(query) > 90
            or query.casefold().replace("’", "'") not in low
        ):
            return None
        if kind in {"call", "dial", "lookup"}:
            if re.search(r"[*#;]|\b(?:then|unless|or|and)\b", low):
                return None
            if re.fullmatch(r"\+?[0-9 ().-]+", query):
                query = re.sub(r"[ ().-]", "", query)
                if not re.fullmatch(r"\+?[0-9]{3,15}", query):
                    return None
            elif not re.fullmatch(r"[^\W\d_][\w.'’ -]{0,63}", query):
                return None
        if kind == "mapSearch" and (
            re.search(
                r"[:/?=&@#<>]|\d{7,}|\b(?:password|passcode|secret)\b",
                query,
                re.IGNORECASE,
            )
            or not any(c.isalpha() for c in query)
        ):
            return None
        command["title" if kind == "event" else "query"] = query
    if kind in {"agenda", "event", "alarm"} and re.search(
        r"\b(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|yesterday|next week|day after tomorrow|every|daily)\b",
        low,
    ):
        return None
    if kind in {"agenda", "event"}:
        day = re.findall(r"\b(today|tomorrow)\b", low)
        if len(day) > 1 or (kind == "event" and not day):
            return {"kind": "needDay"}
        command["day"] = day[0] if day else "today"
    if kind in {"alarm", "event"}:
        at = clock(low)
        if not at:
            return {"kind": "needTime"}
        command.update(at)
    if kind in {"timer", "event"}:
        seconds = duration(low)
        if kind == "event":
            if seconds is None:
                seconds = 3600
            if seconds % 60 or not 60 <= seconds <= 43200:
                return None
            command["minutes"] = seconds // 60
        elif seconds and 1 <= seconds <= 86400:
            command["seconds"] = seconds
        else:
            return {"kind": "needDuration"}
    return command
