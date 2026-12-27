"""Local GGUF inventory shared by Neural Core and the Windows launcher."""
import hashlib
import json
import os
from pathlib import Path
import re
import struct

ROOT = Path(os.environ.get("LENA_MODELS") or Path(__file__).resolve().parents[2] / "Models")
DEFAULT = "MiMo-V2.6-Distill-Qwen-9B-Q6_K.gguf"


def header(path):
    try:
        info = path.lstat()
        if not path.is_file() or getattr(info, "st_file_attributes", 0) & 1024 or path.is_symlink():
            return None
        with path.open("rb") as stream:
            magic, version, tensors, fields = struct.unpack("<4sIQQ", stream.read(24))
        if magic == b"GGUF" and version in (2, 3) and tensors and fields and info.st_size > 24:
            return info.st_size, info.st_mtime_ns
    except (OSError, struct.error):
        pass
    return None


def catalog(root=ROOT):
    if not root.is_dir() or root.is_symlink() or getattr(root.lstat(), "st_file_attributes", 0) & 1024:
        return []
    result = []
    for path in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        name = path.name
        if not re.fullmatch(r"[\w][\w .()+-]*\.gguf", name, re.I):
            continue
        if re.search(r"mmproj|(?:^|[-_. ])(?:lora|adapter|projector|embedding|reranker)(?:[-_. ]|$)|-\d{5}-of-\d{5}", name, re.I):
            continue
        stamp = header(path)
        if not stamp:
            continue
        projector = root / ("mmproj-" + name)
        pair = header(projector)
        key = hashlib.sha256(repr((name, stamp, pair)).encode()).hexdigest()
        result.append(dict(id=key, title=name, vision=bool(pair), size=stamp[0]))
    return result


def describe(current, total, root=ROOT):
    if current == "lena-brain":
        current = DEFAULT
    rows = catalog(root)
    for row in rows:
        size = row["size"] / 2**30
        estimate = size + 1.5
        warning = "May exceed GPU memory. " if total and estimate * 1024 > total else ""
        capability = "Vision projector paired" if row["vision"] else "Text only"
        row.update(active=row["title"].casefold() == current.casefold(),
                   detail=f"{capability} · {size:.2f} GiB · ~{estimate:.1f} GiB full GPU estimate. {warning}")
    return rows


def control():
    from core.config import settings
    return settings.DATA_DIR / "model_control"


def selected(key, root=ROOT):
    row = next((r for r in catalog(root) if r["id"] == key), None)
    if row is None:
        raise ValueError("Model missing or changed. Refresh the inventory.")
    return row


def read_choice(file):
    try:
        return json.loads((control() / file).read_bytes())["id"]
    except (OSError, ValueError, TypeError, KeyError):
        return None


def save_choice(file, key):
    from rules.store import atomic
    control().mkdir(parents=True, exist_ok=True)
    atomic(control() / file, json.dumps({"id": key}).encode())


def launch(key, current, root=ROOT):
    from core.config import settings
    from rules.store import atomic, writer

    name = DEFAULT if current == "lena-brain" else current
    target = selected(key, root)
    if target["title"] == name or not any(r["title"] == name for r in catalog(root)):
        raise ValueError("Invalid selection")
    owner = os.environ.get("LENA_SUPERVISOR", "")
    if not owner.isdecimal() or os.getenv("LENA_MANAGED_MODEL") != "1":
        raise ValueError("Start Lena using Start Lena.cmd with its own model server.")
    folder = control()
    folder.mkdir(parents=True, exist_ok=True)
    with writer(folder):
        if (folder / "pending.json").exists():
            raise ValueError("A change is already pending.")
        save_choice("pending.json", key)
        try:
            atomic(settings.DATA_DIR / "lena.restart", owner.encode())
        except OSError:
            (folder / "pending.json").unlink(missing_ok=True)
            raise


if __name__ == "__main__":
    print(json.dumps({"models": catalog(), "default": DEFAULT}))
