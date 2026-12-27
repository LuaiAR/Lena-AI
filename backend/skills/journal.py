"""Append-only local undo records. Never restore over an unrelated change."""

import hashlib
import json
import shutil
import time
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from core.config import settings

from .protection import _storage_lock, check_edit, destination


def digest(path):
    if path.is_symlink() or path.resolve() != path.absolute():
        raise ValueError("Linked paths cannot be restored")
    if path.is_dir():
        h = hashlib.sha256(b"dir")
        for item in sorted(path.iterdir()):
            h.update(json.dumps([item.name, digest(item)]).encode())
        return h.hexdigest()
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def append(row):
    path = settings.DATA_DIR / "journal.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise PermissionError("Linked journal refused")
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(dict(ts=time.time(), **row)) + "\n")


def record(op, path, dest=None, backup_path=None, trash_path=None):
    append(
        dict(
            id=uuid4().hex,
            op=op,
            path=str(path.absolute()),
            dest=str(dest or ""),
            backup_path=str(backup_path or ""),
            trash_path=str(trash_path or ""),
            hash=digest(trash_path or dest or path),
            backup_hash=digest(backup_path) if backup_path else None,
        )
    )


def prune(name):
    root = settings.DATA_DIR / "backups"
    counts = {}
    for p in sorted(root.iterdir(), reverse=True):
        if not p.name.endswith(".bak") or p.is_symlink() or not p.is_file():
            continue
        try:
            stamp = datetime.strptime(p.name[:22], "%Y%m%d_%H%M%S_%f").timestamp()
        except ValueError:
            continue
        key = p.name[23:].casefold()
        counts[key] = counts.get(key, 0) + 1
        if counts[key] > 20 or stamp < time.time() - 30 * 86400:
            p.unlink()


def move(src, dst, overwrite):
    with _storage_lock:
        check_edit(src)
        check_edit(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        backup = None
        if dst.exists():
            if (
                not overwrite
                or not src.is_file()
                or not dst.is_file()
                or src.samefile(dst)
            ):
                raise ValueError(
                    f"Destination exists: {dst}. Pass overwrite=true to replace it."
                )
            backup = destination("backups", dst.name + ".bak")
            shutil.copyfile(dst, backup)
        shutil.move(str(src), str(dst))
        record("move", src, dest=dst, backup_path=backup)
        if backup:
            prune(dst.name)


def undo(n=1):
    if type(n) is not int or n < 1:
        raise ValueError("n must be a positive integer")
    with _storage_lock:
        journal = settings.DATA_DIR / "journal.jsonl"
        if not journal.is_file() or journal.is_symlink():
            raise ValueError("No journal available")
        rows = [json.loads(line) for line in journal.read_bytes().splitlines()]
        done = {r["undone"] for r in rows if "undone" in r}
        pending = [r for r in reversed(rows) if r.get("id") and r["id"] not in done]
        if len(pending) < n:
            raise ValueError("Not enough reversible changes")
        for row in pending[:n]:
            path = Path(row["path"])
            check_edit(path)
            if path.resolve() != path or path.is_symlink():
                raise ValueError("Linked restore refused")
            op = row["op"]
            current = Path(row["trash_path"] or row["dest"] or path)
            check_edit(current)
            if op == "delete" and current.parent != settings.DATA_DIR / "trash":
                raise ValueError("Invalid trash path")
            if digest(current) != row["hash"]:
                raise ValueError("File changed since operation. Undo refused.")
            backup = Path(row["backup_path"]) if row["backup_path"] else None
            if backup and (
                backup.parent != settings.DATA_DIR / "backups"
                or digest(backup) != row["backup_hash"]
            ):
                raise ValueError("Invalid backup")
            if op in ("delete", "move"):
                if path.exists():
                    raise ValueError("Original path occupied")
                shutil.move(str(current), str(path))
            elif op in ("write", "edit") and not backup:
                shutil.move(str(current), str(destination("trash", current.name)))
            if backup:
                shutil.copyfile(backup, current)
            append({"undone": row["id"]})
    return f"Undid {n} change(s)."
