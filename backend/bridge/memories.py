"""Local memory library. Never send arbitrary metadata or hidden note content."""
from memory.catalog import classify, identity, private, revision, source, updated
from .graph import PRIVATE, clean, uid


def sensitive(text):
    return bool(PRIVATE.search(text) or private({"content": text}))


def library(store):
    notes = store.get_all()
    rows = []
    for note, flags in zip(notes, classify(notes)):
        text = note["content"]
        category = note.get("category", "general")
        hidden = sensitive(text) or sensitive(category)
        origin = str(source(note))
        rows.append(dict(
            id=uid("note", identity(note)), version=revision(note), kind="note",
            title="[private]" if hidden else text[:4000],
            detail="Private" if hidden else category, flags=flags,
            editable=not hidden and len(text) <= 4000 and len(category) <= 48,
            source="[private]" if sensitive(origin) else clean(origin),
            updated=clean(updated(note), 19), status=", ".join(flags) or "Active",
        ))
    return {"rows": sorted(rows, key=lambda r: r["updated"], reverse=True)}


def change(store, data):
    action = data.get("action")
    content, category = data.get("content", ""), data.get("category", "user_note")
    if action in ("add", "edit"):
        if not all(isinstance(v, str) and v.strip() for v in (content, category)):
            raise ValueError("Enter both text and a category.")
        content, category = content.strip(), category.strip()
        if len(content) > 4000 or len(category) > 48 or sensitive(content) or sensitive(category):
            raise ValueError("Check the length and remove any private credentials.")
    if action == "add":
        saved = store.add(content, category, 8, metadata={
            "source": "Neural Core", "reply_style": category == "reply_style"})
        return "Memory saved." if saved else "Already saved. Check archived notes too."
    if action == "edit" and not any(row["editable"] and row["version"] == data.get("version")
                                    for row in library(store)["rows"]):
        raise ValueError("Memory changed or unavailable. Refresh before editing.")
    store.change(data.get("version"), action, content, category)
    return "Memory updated."
