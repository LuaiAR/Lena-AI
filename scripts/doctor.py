"""Check the local Windows desktop installation without launching the model."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from importlib.metadata import PackageNotFoundError, version


def dependencies(lines):
    for raw in lines:
        requirement, _, marker = raw.partition(";")
        if not requirement.strip() or requirement.startswith("#"):
            continue
        if "win32" in marker and sys.platform != "win32":
            continue
        package, expected = requirement.strip().split("==")
        try:
            found = version(package)
        except PackageNotFoundError:
            found = "missing"
        if found != expected:
            yield f"{package} expected {expected}, found {found}"


def check():
    import psutil
    import supervise as s

    problems = list(dependencies((s.ROOT / "backend/requirements.txt").read_text(encoding="utf-8").splitlines()))
    if sys.version_info[:2] != (3, 11):
        problems.append("Use Python 3.11 for the tested configuration")
    print(f"RAM {psutil.virtual_memory().total / 2**30:.1f} GiB, logical CPUs {psutil.cpu_count()}")
    gpu = shutil.which("nvidia-smi.exe")
    if gpu:
        try:
            result = subprocess.run([gpu, "--query-gpu=name,memory.total,memory.free", "--format=csv"],
                                    timeout=8, capture_output=True, text=True, encoding="utf-8", errors="replace")
            print(result.stdout.strip() or "GPU information unavailable")
        except (OSError, subprocess.TimeoutExpired):
            print("GPU query failed")
    else:
        print("NVIDIA GPU information unavailable")
    command = s.desktop_command()
    missing = [label for label, i in (("server", 0), ("model", 2))
               if not Path(command[i]).is_file()]
    if "--mmproj" in command:
        missing += [label for label in ("projector",)
                    if not Path(command[command.index("--mmproj") + 1]).is_file()]
    print("brain", "missing " + ", ".join(missing) if missing else "files present")
    if missing:
        problems.append("Selected brain is incomplete")
    if not (s.ROOT / "frontend/src-tauri/target/release/friday.exe").is_file():
        problems.append("Missing desktop release")
    voice = s.ROOT / "assets/voice"
    if not (voice / "silero_vad.onnx").is_file():
        problems.append("Missing Silero VAD")
    if not any(all((directory / asset).is_file() for asset in ("kokoro-v1.0.onnx", "voices-v1.0.bin"))
               for directory in [voice, *map(Path, s.settings.VOICE_ASSET_DIRS)]):
        problems.append("Missing Kokoro voice pair")
    for problem in problems:
        print(problem)
    print(f"{len(problems)} installation issues")
    return int(bool(problems))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        os.environ["LENA_DATA_DIR"] = temp
        raise SystemExit(check())
