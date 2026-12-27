import difflib
import fnmatch
import os
import re
import subprocess
import tempfile
from pathlib import Path

from .base import SkillResult, SkillResultStatus as Status
from .protection import credential, check_edit, write_with_backup


def model_archive(path):
    """Read only the directory of a model archive, never extract or run its contents."""
    if os.name != "nt" or not re.search(
        r"[ ._-](?:blend|fbx|obj|glb|gltf|stl|xps|dae|usd[acz]?)\.(?:7z|zip|rar)$", path.name, re.I
    ):
        return None
    tar = Path(os.environ["SystemRoot"]) / "System32" / "tar.exe"
    try:
        with tempfile.TemporaryFile() as listing:
            result = subprocess.run(
                [str(tar), "-tf", str(path.resolve())], stdin=subprocess.DEVNULL,
                stdout=listing, stderr=subprocess.DEVNULL, timeout=15,
                encoding="utf-8", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW)
            if result.returncode or listing.tell() > 4_000_000:
                return {"verified": False}
            listing.seek(0)
            names = listing.read().decode("utf-8", errors="replace").splitlines()
    except (OSError, subprocess.TimeoutExpired):
        return {"verified": False}
    ext = path.stem.lower().replace("_", " ").replace("-", " ").replace(".", " ").split()[-1]
    matches = [n for n in names if n.lower().endswith("." + ext) and not credential(n)]
    return dict(verified=True, entry_count=len(names), matching_count=len(matches),
                matching_models=[name[:512] for name in matches[:12]])


def tool(name, /, required="", **props):
    schema = {"type": "object", "properties": {
        k: ({"type": v} if isinstance(v, str) else v) for k, v in props.items()
    }, "required": required.split()}
    return {"type": "function", "function": {"name": name, "parameters": schema}}


S = "string"
I = "integer"
TOOLS = [
    tool("read_file", "path", path=S, offset_line=I, limit_lines=I, max_chars=I),
    tool("list_directory", "path", path=S, depth=I, max_entries=I, sort={"enum": ["name", "modified"]}),
    tool("search_files", "root pattern", root=S, pattern=S, mode={"enum": ["names", "content"]},
         glob=S, max_results=I),
    tool("edit_file", "path old_text new_text", path=S, old_text=S, new_text=S, replace_all="boolean"),
    tool("append_file", "path content", path=S, content=S, start_line="boolean"),
]


def ok(message, **data):
    return SkillResult(status=Status.SUCCESS, message=message, data=data)


def listing(root, depth=1, max_entries=200, sort="name"):
    items = []
    if not root.is_dir():
        raise ValueError(f"Not a directory: {root}")
    def walk(folder, levels):
        key = (lambda p: -p.stat().st_mtime) if sort == "modified" else (lambda p: p.name.casefold())
        for p in sorted(folder.iterdir(), key=key):
            yield p
            if levels > 1 and p.is_dir() and p.resolve() == p and not credential(p):
                yield from walk(p, levels - 1)
    for p in walk(root, max(1, depth)):
        if len(items) >= max_entries:
            return ok("Listing truncated", path=str(root), items=items, truncated=True)
        items.append(dict(name=str(p.relative_to(root)), type="dir" if p.is_dir() else "file",
                          size=p.stat().st_size if p.is_file() else None))
    return ok(f"Listed {len(items)} items in {root}", path=str(root), items=items, truncated=False)


def page(path, max_chars=32000, offset_line=1, limit_lines=200):
    if not path.exists():
        return SkillResult(status=Status.ERROR, message=f"File not found: {path}", data={"reason": "not_found"})
    if not path.is_file():
        return SkillResult(status=Status.ERROR, message=f"Not a file: {path}")
    if min(max_chars, offset_line, limit_lines) < 1:
        raise ValueError("Page limits must be positive")
    lines = []
    total = 0
    truncated = False
    with path.open(encoding="utf-8", errors="replace") as stream:
        for total, line in enumerate(stream, 1):
            if total < offset_line:
                continue
            if len(lines) >= limit_lines or max_chars <= 0:
                truncated = True
                continue
            row = f"{total}: {line}"
            truncated |= len(row) > max_chars
            lines.append(row[:max_chars])
            max_chars -= len(row)
    return ok(f"Read {path}", path=str(path), content="".join(lines), total_lines=total, truncated=truncated)


def search(root, pattern, mode="names", glob="**/*", max_results=100):
    if credential(root) or not root.is_dir():
        raise ValueError(f"Not a searchable directory: {root}")
    if max_results < 1:
        raise ValueError("max_results must be positive")
    ignored = {".git", "node_modules", "__pycache__", ".venv", "dist"}
    try:
        regex = re.compile(re.escape(pattern[8:]) if pattern.startswith("literal:") else pattern)
    except re.error:
        regex = re.compile(re.escape(pattern))
    hits = []
    for folder, dirs, files in os.walk(root):
        base = Path(folder)
        dirs[:] = sorted(d for d in dirs if d.casefold() not in ignored and
                         (base / d).resolve() == base / d and not credential(base / d))
        for name in sorted(files):
            p = base / name
            if credential(p) or p.is_symlink() or not p.is_file():
                continue
            rel = p.relative_to(root).as_posix().casefold()
            def matches(expr):
                expr = expr.casefold().replace("\\", "/")
                return (fnmatch.fnmatchcase(rel, expr) or fnmatch.fnmatchcase(name.casefold(), expr)
                        or expr.startswith("**/") and fnmatch.fnmatchcase(rel, expr[3:]))
            if not matches(glob) or (mode == "names" and not matches(pattern)):
                continue
            try:
                with p.open("rb") as stream:
                    if b"\0" in stream.read(8192):
                        continue
                    if mode == "names":
                        hits.append({"file": str(p)})
                    else:
                        stream.seek(0)
                        for i, raw in enumerate(stream, 1):
                            line = raw.decode("utf-8", "replace")
                            if match := regex.search(line):
                                start = max(0, match.start() - 80)
                                hits.append(dict(file=str(p), line=i, snippet=line[start:start+240].rstrip()))
                                if len(hits) >= max_results:
                                    break
            except OSError:
                continue
            if len(hits) >= max_results:
                return ok("Result limit reached", results=hits, truncated=True)
    return ok(f"{len(hits)} matches", results=hits, truncated=False)


def change(path, old_text=None, new_text="", replace_all=False, content="", start_line=False):
    check_edit(path)
    before = path.read_bytes().decode("utf-8") if path.exists() or old_text is not None else ""
    def native(text):
        return text.replace("\r\n", "\n").replace("\n", "\r\n") if "\r\n" in before else text
    if old_text is None:
        if start_line and before and not before.endswith(("\r", "\n")) and content and not content.startswith(("\r", "\n")):
            content = "\n" + content
        after = before + native(content)
    else:
        old_text = native(old_text)
        count = before.count(old_text)
        if not old_text or not count or (count > 1 and not replace_all):
            candidates = [i for i, line in enumerate(before.splitlines(), 1)
                          if old_text.partition("\n")[0].strip() in line]
            return SkillResult(status=Status.ERROR,
                message=f"{count} matches. Candidate lines: {candidates[:40]}")
        after = before.replace(old_text, native(new_text))
    backup = write_with_backup(path, after, exact=True)
    diff = difflib.unified_diff(before.splitlines(), after.splitlines(), "before", "after", lineterm="")
    from itertools import islice
    return ok(f"Updated {path}", path=str(path), diff="\n".join(islice(diff, 40)),
              overwrote=bool(backup), backup_path=str(backup) if backup else None)
