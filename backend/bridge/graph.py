"""Deterministic graph projection. Never walk document folders or emit document text."""
import hashlib
import re
import threading
import json
from contextvars import ContextVar
from collections import Counter, defaultdict
from itertools import zip_longest

from experience.store import SECRET
from memory.long_term import _terms
from resources.monitor import monitor

PRIVATE = re.compile(r"clipboard|(?:api|private|access|secret)[_-]?key|password|passphrase|"
                     r"(?i:bearer)\s|(?:tool_)?arguments['\"]?\s*[:=]|-----BEGIN|"
                     r"(?:file[_ ]?contents?|raw[_ ]?args|authorization|cookie)\s*[:=]", re.I)


local_display = ContextVar("local_display", default=False)
private_fragments = ContextVar("private_fragments", default=None)


def protect_result(tool, arguments, result):
    parts = private_fragments.get()
    if parts is None:
        return
    if arguments:
        parts.extend([json.dumps(arguments, ensure_ascii=False), json.dumps(arguments, separators=(",",":"))])
    if tool in ("clipboard_action", "read_file") and isinstance(result.data, dict):
        value = result.data.get("content" if tool=="read_file" else "text")
        if isinstance(value, str) and value.strip():
            parts.append(value.strip())


def safe_reply(value):
    for item in private_fragments.get() or []:
        value = value.replace(item, "[private]")
    if PRIVATE.search(value) or SECRET.search(value):
        return "[private]"
    return value[:10000]


def clean(value, limit=200):
    if not isinstance(value, (str, int, float)):
        return ""
    text = str(value)
    if not local_display.get() and (PRIVATE.search(text) or SECRET.search(text)):
        return "[private]"
    return " ".join(text.split())[:limit]


def uid(kind, key):
    return kind + "-" + hashlib.sha256(str(key).encode()).hexdigest()[:14]


def build(data):
    nodes, links, seen, terms = {}, [], set(), {}
    groups = defaultdict(list)
    records = []
    reserved = min(60, len({name for skill in data.get("skill",[]) for name in skill.get("tools",[])}))
    for batch in zip_longest(*(data.get(k, []) for k in ("note", "document", "lesson", "task", "skill"))):
        for row in batch:
            if row is None or len(nodes) >= 400-reserved:
                continue
            kind, key = row["type"], row["key"]
            ident = uid(kind, key)
            status = row.get("status", "assumed")
            nodes[ident] = dict(id=ident, type=kind, label=clean(row["label"], 90),
                                status=status if status in ("verified","assumed","outdated","flagged") else "assumed",
                                source=clean(row.get("source", "")), excerpt=clean(row.get("excerpt", "")),
                                updated_at=clean(row.get("updated_at", "")))
            terms[ident] = _terms(" ".join((nodes[ident]["label"], clean(row.get("keywords", row.get("excerpt", "")))))) - {"private"}
            if row.get("origin"):
                groups[row["origin"]].append(ident)
            records.append((ident, row))
        if len(nodes) >= 400-reserved:
            break

    def connect(a, b, kind):
        if a in nodes and b in nodes and a != b and len(links) < 1200 and (a,b,kind) not in seen:
            links.append(dict(source=a, target=b, type=kind))
            seen.add((a,b,kind))

    for ident, row in records:
        for name in row.get("tools", []):
            tool = uid("tool", name)
            if tool not in nodes and len(nodes) < 400:
                nodes[tool] = dict(id=tool, type="tool", label=clean(name), source=nodes[ident]["label"],
                                   excerpt="Registered tool", status="verified", updated_at="")
    for ident, row in records:
        for kind, target_type, key in row.get("links", []):
            connect(ident, uid(target_type, key), kind)
    for group in groups.values():
        for a, b in zip(group, group[1:]):
            connect(a, b, "same source")
    for ident, row in records:
        for name in row.get("tools", []):
            connect(ident, uid("tool", name), "uses")
    frequency = Counter(term for words in terms.values() for term in words)
    for key, words in terms.items():
        tags = sorted((w for w in words if 2 <= frequency[w] <= max(4,len(terms)//4) and len(w)>3),
                      key=lambda w:(-frequency[w],w))[:3]
        if tags and nodes[key]["excerpt"] != "[private]" and nodes[key]["label"] != "[private]":
            nodes[key]["topics"] = tags
    counts = Counter()
    keys = sorted(terms)
    pairs = [(-len(terms[a] & terms[b]), a, b) for i,a in enumerate(keys) for b in keys[i+1:]
             if len(terms[a] & terms[b]) >= 2]
    for _, a, b in sorted(pairs):
        if len(links) == 1200:
            break
        if counts[a] < 5 and counts[b] < 5:
            connect(a, b, "keywords")
            counts.update([a,b])
    return dict(nodes=list(nodes.values()), edges=links)


def pages(items):
    return [items[i:i+50] for i in range(0, len(items), 50)]


class Graph:
    def __init__(self):
        self.lock = threading.Lock()
        self.stamp = None
        self.cached = {"nodes": [], "edges": []}

    def read(self, snapshot, force=False):
        with self.lock:
            stamp = snapshot.stamp()
            deferred = False
            if force or stamp != self.stamp:
                if monitor.can_run_background():
                    self.cached = build(snapshot.records())
                    self.stamp = stamp
                else:
                    deferred = True
            return dict(node_pages=pages(self.cached["nodes"]), edge_pages=pages(self.cached["edges"]),
                        deferred=deferred, files=[], file_links=[])
