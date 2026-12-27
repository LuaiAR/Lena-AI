"""Finite, idempotent desktop work on approved, encrypted inbox text."""

import hashlib
import json
import re
import time
from collections import Counter

from .gateway import atomic_write


def analyze(folder, device, ticket):
    import win32crypt

    if not all(re.fullmatch("[a-f0-9]{64}", x) for x in (device, ticket)):
        raise ValueError("Invalid identifier")
    path = folder / "exchange" / device / "inbox" / ticket
    result = path.with_suffix(".result")
    if result.is_file():
        return json.loads(result.read_text(encoding="utf-8"))
    raw = win32crypt.CryptUnprotectData(path.read_bytes(), None, None, None, 1)[1]
    if len(raw) > 24000 or hashlib.sha256(raw).hexdigest() != ticket:
        raise ValueError("Invalid document")
    text = raw.decode("utf-8")
    words = text.casefold().split()
    counts = Counter(words)
    report = {
        "task": "Text statistics",
        "ticket": ticket,
        "status": "done",
        "words": len(words),
        "unique_words": len(counts),
        "lines": len(text.splitlines()),
        "characters": len(text),
        "minutes_to_read": (len(words) + 199) // 200,
        "completed": int(time.time()),
    }
    atomic_write(result, json.dumps(report).encode())
    return report


def submit(folder, device, ticket):
    """Journal accepted work before reading the approved document."""
    if not all(re.fullmatch("[a-f0-9]{64}", x) for x in (device, ticket)):
        raise ValueError()
    source = folder / "exchange" / device / "inbox" / ticket
    if not source.is_file():
        raise FileNotFoundError()
    marker = source.with_suffix(".pending")
    atomic_write(marker, b"statistics-v1")
    result = analyze(folder, device, ticket)
    marker.unlink(missing_ok=True)
    return result


def recover(folder):
    """Only resume known, idempotent tasks with current permission."""
    counts = {"done": 0, "blocked": 0, "failed": 0}
    for marker in (folder / "exchange").glob("*/inbox/*.pending"):
        device = marker.parent.parent.name
        try:
            if (
                not re.fullmatch("[a-f0-9]{64}", device)
                or marker.read_bytes() != b"statistics-v1"
            ):
                raise ValueError()
            grant = folder / (device + ".json")
            scopes = (
                json.loads(grant.read_text(encoding="utf-8")) if grant.exists() else []
            )
            if not isinstance(scopes, list) or "analyze" not in scopes:
                counts["blocked"] += 1
                continue
            submit(folder, device, marker.stem)
            counts["done"] += 1
        except (OSError, ValueError, RuntimeError):
            counts["failed"] += 1
    return counts


def status(folder, device):
    if not re.fullmatch("[a-f0-9]{64}", device):
        raise ValueError()
    inbox = folder / "exchange" / device / "inbox"
    rows = []
    for file in inbox.glob("*"):
        if file.suffix not in (".result", ".pending") or not re.fullmatch(
            "[a-f0-9]{64}", file.stem
        ):
            continue
        if file.suffix == ".pending" and file.with_suffix(".result").exists():
            continue
        rows.append(
            {
                "ticket": file.stem,
                "state": "completed"
                if file.suffix == ".result"
                else "pending recovery",
                "updated": int(file.stat().st_mtime),
            }
        )
    return sorted(rows, key=lambda row: row["updated"], reverse=True)[:32]
