"""Integrity checks for approved local extensions."""
import hashlib
import json
import os
import tempfile
from threading import Lock

from core.config import settings

_lock = Lock()


def manifest():
    return settings.DATA_DIR / "custom_skill_trust.json"


def digest(source):
    return hashlib.sha256(source).hexdigest()


def entries():
    path = manifest()
    if path.is_symlink():
        raise ValueError("Refusing linked trust manifest")
    try:
        data = json.loads(path.read_bytes())
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError("Invalid trust manifest")
    return data


def record(name, source):
    with _lock:
        data = entries()
        data[name] = digest(source)
        path = manifest()
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            try:
                tmp.write(json.dumps(data, indent=2).encode())
                tmp.flush()
                os.fsync(tmp.fileno())
                tmp.close()
                os.replace(tmp.name, path)
            finally:
                tmp.close()
                if os.path.exists(tmp.name):
                    os.unlink(tmp.name)
