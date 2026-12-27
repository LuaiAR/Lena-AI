"""Foreground, display-only snapshots for explicitly authorized phones."""
import json
import sqlite3
from contextlib import closing

from bridge.graph import PRIVATE
from core.projects_db import ProjectsDB
from experience.store import SECRET
from memory.catalog import classify, eligible, metadata


def shareable(*fields):
    return not any(PRIVATE.search(field) or SECRET.search(field) for field in fields)


def snapshot(root):
    path = root / "turns.sqlite"
    recent = []
    if path.exists():
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            for question, answer in db.execute(
                "SELECT user, assistant FROM turns ORDER BY id DESC LIMIT 20"
            ):
                if shareable(question, answer):
                    recent.append(question[:500] + "\n\n" + answer[:1200])
    projects = [
        "\n".join(fields)[:900]
        for row in ProjectsDB(root).all("active")[:20]
        for fields in [[row[k] for k in ("name", "objective", "state")]]
        if shareable(*fields)
    ]
    path = root / "memory" / "long_term.json"
    notes = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else []
    memory = [
        note["content"][:400]
        for note, flags in zip(notes, classify(notes), strict=True)
        if eligible(flags) and not metadata(note).get("private") and shareable(note["content"])
    ]
    return {"Recent": recent, "Projects": projects, "Memory": memory[-30:][::-1]}
