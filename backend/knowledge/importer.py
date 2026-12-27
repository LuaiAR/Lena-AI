"""Bounded local document extraction. No code execution or network fetches."""
import io
import os
import stat
import zipfile
from pathlib import Path

from skills.protection import sensitive
from .store import digest

LIMIT = 2 * 1024 * 1024
PLAIN = {".txt", ".md", ".rst", ".csv", ".json", ".py"}


def safe(path):
    if sensitive(path) or str(path).startswith(("\\\\", "//")):
        return False
    for part in (path, *path.parents):
        if part == part.parent:
            continue
        if part.name.startswith(".") or part.is_symlink():
            return False
        attrs = getattr(part.lstat(), "st_file_attributes", 0)
        if attrs & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM | stat.FILE_ATTRIBUTE_REPARSE_POINT):
            return False
    return not sensitive(path.resolve())


def extract(ext, data):
    if ext in PLAIN:
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            return data.decode("utf-16")
        return data.decode("utf-8-sig", errors="replace")
    if ext == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError:
            try:
                from PyPDF2 import PdfReader
            except ImportError:
                raise ValueError("PDF skipped: pypdf or PyPDF2 unavailable")
        return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)
    if ext == ".docx":
        try:
            from docx import Document
        except ImportError:
            raise ValueError("DOCX skipped: python-docx unavailable")
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(entry.file_size for entry in archive.infolist()) > 16 * LIMIT:
                raise ValueError("DOCX expanded size exceeds limit")
        doc = Document(io.BytesIO(data))
        return "\n".join([p.text for p in doc.paragraphs] +
                         [cell.text for table in doc.tables for row in table.rows for cell in row.cells])
    raise ValueError("Unsupported format")


def import_path(store, path):
    if not isinstance(path, str) or not path.strip():
        raise ValueError("A local file or folder path is required")
    root = Path(path).expanduser().absolute()
    report = {"files": 0, "added": 0, "skipped": {}, "limit_reached": False}

    def skip(reason):
        report["skipped"][reason] = report["skipped"].get(reason, 0) + 1

    def candidates():
        if not safe(root):
            skip("Sensitive, linked, hidden or system path")
            return
        if root.is_file():
            yield root
            return
        for folder, dirs, names in os.walk(root):
            dirs[:] = sorted(d for d in dirs if safe(Path(folder) / d))
            for name in sorted(names):
                yield Path(folder) / name

    for count, file in enumerate(candidates()):
        if count >= 200:
            report["limit_reached"] = True
            break
        try:
            if not safe(file) or not file.is_file():
                skip("Sensitive, linked, hidden or system path")
                continue
            if file.stat().st_size > LIMIT:
                skip("Over 2 MB")
                continue
            ext = file.suffix.casefold()
            if ext not in PLAIN | {".docx", ".pdf"}:
                skip("Unsupported format")
                continue
            with file.open("rb") as stream:
                data = stream.read(LIMIT+1)
            if len(data) > LIMIT:
                skip("Over 2 MB")
                continue
            text = extract(ext, data)
        except ValueError as exc:
            reason = str(exc)
            skip(reason if reason.startswith(("PDF skipped:", "DOCX skipped:", "DOCX expanded")) else "Invalid document")
            continue
        except Exception:
            skip("Unreadable document")
            continue
        report["added"] += store.ingest(file.resolve(), digest(data), text)
        report["files"] += 1
    if report["files"]:
        store.backup()
    return report
