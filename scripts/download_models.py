"""Fetch pinned Silero VAD v5.1.2 explicitly, never at import."""

import hashlib
from pathlib import Path

import httpx

URL = "https://raw.githubusercontent.com/snakers4/silero-vad/v5.1.2/src/silero_vad/data/silero_vad.onnx"
SHA256 = "2623a2953f6ff3d2c1e61740c6cdb7168133479b267dfef114a4a3cc5bdd788f"
TARGET = Path(__file__).resolve().parents[1] / "assets" / "voice" / "silero_vad.onnx"


def download(path=TARGET):
    data = (
        path.read_bytes()
        if path.exists()
        else httpx.get(URL, timeout=60).raise_for_status().content
    )
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise ValueError("Silero SHA-256 mismatch")
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as out:
            out.write(data)
    print(path, SHA256)


if __name__ == "__main__":
    download()
