"""Read paired phones without restoring revoked grants."""
import json
import re

from .gateway import ALLOWED

RETIRED = {"social", "social_admin", "quant_read"}


def devices(root, *, include_paused=False):
    for path in sorted(root.glob("*.json")):
        if re.fullmatch("[a-f0-9]{64}", path.stem):
            scopes = json.loads(path.read_text(encoding="utf-8"))
            if include_paused and scopes == {"paused": True}:
                yield path.stem, set()
            elif isinstance(scopes, list) and scopes and all(
                isinstance(s, str) and s in ALLOWED | RETIRED for s in scopes
            ):
                active = set(scopes) & ALLOWED
                if active or include_paused:
                    yield path.stem, active
