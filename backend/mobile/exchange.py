"""Bounded, opt-in text exchange. Neither device supplies a filesystem path."""

import hashlib
import re
from pathlib import Path

from .gateway import atomic_write


def exchange(folder, device, op, body):
    import win32crypt

    if not re.fullmatch("[a-f0-9]{64}", device):
        raise ValueError()
    root = folder / "exchange" / device
    if op == "receive":
        ticket = body["ticket"]
        if not re.fullmatch("[a-f0-9]{64}", ticket):
            raise ValueError()
        path = root / "outbox" / ticket
        if path.stat().st_size > 40000:
            raise ValueError()
        raw = win32crypt.CryptUnprotectData(path.read_bytes(), None, None, None, 1)[1]
        if hashlib.sha256(raw).hexdigest() != ticket:
            raise ValueError()
        return {"ticket": ticket, "text": raw.decode("utf-8")}
    if op not in {"upload", "export"}:
        raise ValueError()
    raw = body["text"].encode("utf-8")
    if not 0 < len(raw) <= 24000 or b"\x00" in raw:
        raise ValueError()
    ticket = hashlib.sha256(raw).hexdigest()
    path = root / ("outbox" if op == "export" else "inbox") / ticket
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if (
            win32crypt.CryptUnprotectData(path.read_bytes(), None, None, None, 1)[1]
            != raw
        ):
            raise ValueError()
        return {"ticket": ticket, "duplicate": True}
    if sum(1 for _ in path.parent.iterdir()) >= 32:
        raise ValueError()
    atomic_write(
        path, win32crypt.CryptProtectData(raw, "Lena document", None, None, None, 1)
    )
    return {"ticket": ticket, "duplicate": False}


def desktop(folder, device, ticket, destination):
    import win32crypt

    if not all(re.fullmatch("[a-f0-9]{64}", v) for v in (device, ticket)):
        raise ValueError()
    blob = (folder / "exchange" / device / "inbox" / ticket).read_bytes()
    raw = win32crypt.CryptUnprotectData(blob, None, None, None, 1)[1]
    if (
        hashlib.sha256(raw).hexdigest() != ticket
        or destination.suffix.lower() != ".txt"
    ):
        raise ValueError()
    with destination.open("xb") as f:
        f.write(raw)


if __name__ == "__main__":
    import argparse
    import os

    parser = argparse.ArgumentParser()
    parser.add_argument("device")
    parser.add_argument("file", type=Path)
    parser.add_argument("--collect")
    args = parser.parse_args()
    base = Path(os.environ["LOCALAPPDATA"]) / "LenaMobile"
    if args.collect:
        desktop(base, args.device, args.collect, args.file)
    else:
        if args.file.suffix.lower() != ".txt" or args.file.stat().st_size > 24000:
            parser.error("Select a small UTF-8 .txt file")
        print(
            exchange(
                base,
                args.device,
                "export",
                {"text": args.file.read_text(encoding="utf-8")},
            )["ticket"]
        )
