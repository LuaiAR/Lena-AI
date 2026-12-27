"""Derived memory state. Reading a legacy note never migrates it on disk."""
import hashlib
import json
import re
from collections import defaultdict
from datetime import datetime, timezone


def metadata(note):
    value = note.get("metadata")
    return value if isinstance(value, dict) else {}


def revision(note):
    return hashlib.sha256(json.dumps(note, sort_keys=True).encode()).hexdigest()[:24]


def identity(note):
    return note.get("id") or revision(note)


def source(note):
    meta = metadata(note)
    if meta.get("experience"):
        return "Approved lesson"
    return meta.get("source_path") or meta.get("source") or "Saved note"


def updated(note):
    return metadata(note).get("updated_at") or note.get("created_at", "")


def private(note):
    # Deferred import because experience.store also uses the memory tokenizer.
    from experience.store import SECRET
    # Uniform padding can match the long-token heuristic without carrying a secret.
    return any(len(set(match.group())) > 1 for text in (note["content"], note.get("category", ""))
               for match in SECRET.finditer(text))


def classify(notes):
    """Flag only explicit competing values. Free-form similarity isn't a contradiction."""
    flags = [[] for _ in notes]
    exact = defaultdict(list)
    values = defaultdict(lambda: defaultdict(list))
    now = datetime.now(timezone.utc)
    for i, note in enumerate(notes):
        meta = metadata(note)
        if meta.get("archived"):
            flags[i].append("Archived")
            continue
        if private(note):
            flags[i].append("Private")
            continue
        if meta.get("needs_review"):
            flags[i].append("Needs review")
        text = " ".join(note["content"].casefold().split())
        exact[text].append(i)
        category = note.get("category", "").casefold()
        if meta.get("reply_style"):
            values["reply style"][text].append(i)
        elif match := re.fullmatch(r"(?:my |our )?([\w -]{2,48}?)\s*(?:=|:| is )\s*(.+)", text):
            key = match[1].strip()
            if category in ("preference", "profile") or text.startswith(("my ", "our ")):
                values[key][match[2].rstrip(".")].append(i)
        if category in ("temporary", "project"):
            try:
                age = now - datetime.fromisoformat(meta.get("checked_at") or note.get("created_at", "")).astimezone(timezone.utc)
                if age.days >= (30 if category == "temporary" else 180):
                    flags[i].append("Check age")
            except (ValueError, TypeError):
                pass
    for group in exact.values():
        if len(group) > 1:
            for i in group:
                flags[i].append("Duplicate")
    for group in values.values():
        if len(group) > 1:
            for indices in group.values():
                for i in indices:
                    flags[i].append("Possible conflict")
    return flags


def eligible(flags):
    return not set(flags).intersection({"Archived", "Private", "Needs review", "Possible conflict"})
