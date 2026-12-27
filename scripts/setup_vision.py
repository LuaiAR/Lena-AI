"""Fetch pinned optional local vision weights. No repository code is run."""
import hashlib
import os
from pathlib import Path
import subprocess

FILES = {
    "Qwen3.5-2B-Q4_K_M.gguf":"aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223",
    "mmproj-F16.gguf":"7035e9cb8d7c6a9681d07eef9a364783e86ea4cd73faab2eabb4f43a101830c7",
}
BASE = "https://huggingface.co/unsloth/Qwen3.5-2B-GGUF/resolve/f6d5376be1edb4d416d56da11e5397a961aca8ae/"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    folder = Path(os.getenv("LENA_MODELS") or Path(__file__).resolve().parents[1]/"Models")/"vision"
    folder.mkdir(parents=True, exist_ok=True)
    for filename, expected in FILES.items():
        dest = folder / filename
        if not dest.exists():
            temp = dest.with_suffix(".gguf.partial")
            if not temp.exists() or digest(temp)!=expected:
                subprocess.run(["curl","-fsSL","--proto","=https","--retry","3","-C","-",
                                "-o",str(temp),BASE+filename],check=True)
            if digest(temp)!=expected:
                raise ValueError("Unexpected download digest: "+filename)
            temp.rename(dest)
        elif digest(dest)!=expected:
            raise ValueError("Existing file differs: "+filename)
        print("Verified",filename,flush=True)


if __name__ == "__main__":
    main()
