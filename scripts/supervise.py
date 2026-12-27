"""Windows process owner. The model service can be shared by multiple applications."""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import tempfile
from collections import deque
from pathlib import Path

import httpx
import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from core.config import settings
from bridge import model_catalog as models_api
from rules.store import atomic, writer


def alive(record):
    try:
        return psutil.Process(record["pid"]).create_time() == record["created"]
    except (KeyError, TypeError, ValueError, psutil.NoSuchProcess):
        return False


def acquire(path, restart, stop=False):
    with writer(path.parent):
        if path.exists():
            try:
                record = json.loads(path.read_bytes())
            except ValueError:
                record = {}
            if alive(record):
                if stop:
                    atomic(path.with_suffix(".stop"), str(record["pid"]).encode())
                elif restart:
                    atomic(path.with_suffix(".restart"), str(record["pid"]).encode())
                return False
        if stop:
            return False
        path.with_suffix(".stop").unlink(missing_ok=True)
        atomic(path, json.dumps(dict(pid=os.getpid(), created=psutil.Process().create_time())).encode())
        return True


def healthy():
    try:
        return httpx.get(settings.LLAMA_BASE_URL.removesuffix("/v1")+"/health",
                         trust_env=False,timeout=2).raise_for_status().json()["status"] == "ok"
    except (httpx.HTTPError, KeyError, ValueError):
        return False


def delay(crashes, now):
    while crashes and now - crashes[0] >= 300:
        crashes.popleft()
    if len(crashes) >= 5:
        return None
    crashes.append(now)
    return 2 ** (len(crashes)-1)


def log(message):
    with (settings.LOGS_DIR/"supervisor.log").open("a", encoding="utf-8") as out:
        print(time.strftime("%Y-%m-%d %H:%M:%S"), message, file=out)


BRAIN = {
    # Dense 9B fully on the GPU: small VRAM/RAM footprint, fast startup.
    "model": "MiMo-V2.6-Distill-Qwen-9B-Q6_K.gguf",
    "display": "MiMo-V2.6-Distill-Qwen-9B (Q6_K)",
    "extra": ["--load-mode", "none"],
    "load_timeout": 180,
}


def profile(key):
    row = models_api.selected(key)
    filename = row["title"]
    return {**BRAIN, "model": filename,
            "display": Path(filename).stem,
            "projector": "mmproj-" + filename if row["vision"] else "",
            "extra": [] if filename != BRAIN["model"] else BRAIN["extra"]}


def initial_profile():
    key = models_api.read_choice("active.json")
    if key:
        try:
            return profile(key)
        except ValueError:
            log("Saved model unavailable or changed. Trying original model.")
    if not (models_api.ROOT / BRAIN["model"]).exists():
        rows = models_api.catalog()
        if len(rows) == 1:
            return profile(rows[0]["id"])
    return BRAIN


def smoke():
    # Require the structured response used by the shared decision layer.
    from agent.intent import probe
    probe()


def stop_owned(server):
    if server is not None and server.poll() is None:
        server.terminate()
        server.wait(timeout=15)


def switch(server, brain, stop):
    pending = models_api.control() / "pending.json"
    key = models_api.read_choice("pending.json")
    pending.unlink(missing_ok=True)
    if not key or server is None:
        return server, brain
    try:
        candidate = profile(key)
    except ValueError:
        os.environ["LENA_MODEL_NOTICE"] = "Selection changed. Refresh and choose the model again."
        log("Switch cancelled: model inventory changed.")
        return server, brain
    stop_owned(server)
    replacement = None
    try:
        replacement = start_desktop_server(stop, candidate)
        if replacement is None:
            return None, brain
        smoke()
        models_api.save_choice("active.json", key)
        os.environ["LENA_MODEL_NOTICE"] = "Local model checks passed. Saved as default."
        log("Model activated: " + candidate["display"])
        return replacement, candidate
    except Exception as exc:
        os.environ["LENA_MODEL_NOTICE"] = "Loading or routing failed. Previous model restored."
        stop_owned(replacement)
        log("Model check failed (" + type(exc).__name__ + "). Restoring " + brain["display"])
        return start_desktop_server(stop, brain), brain


def desktop_command(brain=None):
    brain = brain or BRAIN
    models = Path(os.getenv("LENA_MODELS") or ROOT / "Models")
    model = models / brain["model"]
    executable = (os.getenv("LENA_LLAMA_SERVER") or shutil.which("llama-server.exe")
                  or Path(ROOT.anchor) / "Tools" / "llama.cpp" / "llama-server.exe")
    command = [str(executable), "-m", str(model)]
    projector = brain.get("projector", (os.getenv("LENA_MMPROJ") or "").strip())
    if projector:
        path = Path(projector)
        command += ["--mmproj", str(path if path.is_absolute() else models / path)]
    return command + [
            "--alias", "lena-brain", "--host", "127.0.0.1", "--port", "8080",
            "-ngl", "99" if brain["model"] == BRAIN["model"] else "auto", "-fa", "on", "-c", "16384", "--cache-type-k", "q8_0",
            "--cache-type-v", "q8_0", "--parallel", "1", "--jinja", "-b", "2048",
            "-ub", "512", "--reasoning", "off"] + list(brain["extra"])


def start_desktop_server(stop, brain=None):
    # Explorer may have no PowerShell 7 and may disallow .ps1 execution.
    brain = brain or BRAIN
    command = desktop_command(brain)
    log(f"Brain: {brain['display']}")
    checks = [("model", command[2])]
    if "--mmproj" in command:
        checks.append(("projector", command[command.index("--mmproj") + 1]))
    for label, path in checks:
        if not Path(path).is_file():
            log(f"Missing {label}. Check LENA_MODELS and LENA_MMPROJ.")
            raise FileNotFoundError(path)
    with tempfile.NamedTemporaryFile(prefix="lena-server-", suffix=".log", delete=False) as output:
        log(f"Starting desktop model server. Diagnostic log {Path(output.name).name} in TEMP")
        server = subprocess.Popen(command, cwd=ROOT, stdin=subprocess.DEVNULL,
                                  stdout=output, stderr=subprocess.STDOUT,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    ready = False
    try:
        deadline = time.monotonic() + brain["load_timeout"]
        while not stop.exists():
            if server.poll() is not None:
                log(f"Model server exited with code {server.returncode}")
                raise RuntimeError("Model server failed")
            if healthy():
                ready = True
                return server
            if time.monotonic() >= deadline:
                raise TimeoutError("Model server health check")
            time.sleep(.5)
    finally:
        if not ready and server.poll() is None:
            server.terminate()
            server.wait(timeout=10)


def run(args):
    lock = settings.DATA_DIR / "lena.lock"
    if not acquire(lock, args.restart, args.stop):
        if args.stop:
            return 0
        log("Restart requested" if args.restart else "Already running")
        return 0
    crashes = deque()
    ui_process = server = None
    stop = lock.with_suffix(".stop")
    try:
        brain = BRAIN
        original_projector = os.getenv("LENA_MMPROJ", "")
        needs_server = not healthy()
        if needs_server and args.desktop:
            brain = initial_profile()
            (models_api.control() / "pending.json").unlink(missing_ok=True)
            try:
                server = start_desktop_server(stop, brain)
            except (OSError, RuntimeError, TimeoutError):
                if brain == BRAIN:
                    raise
                os.environ["LENA_MODEL_NOTICE"] = "Saved model could not start. Using the original model."
                log("Saved model failed at startup. Restoring original.")
                brain = BRAIN
                server = start_desktop_server(stop, brain)
        elif needs_server:
            # Keep the long-lived server independent of the supervisor's console pipes.
            with tempfile.TemporaryFile() as output:
                launch = subprocess.run(
                    [shutil.which("pwsh.exe") or "powershell.exe", "-NoProfile", "-File",
                     str(ROOT / "scripts/start_llama.ps1")],
                    cwd=ROOT, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                    timeout=200, encoding="utf-8", errors="replace")
                output.seek(0)
                message = output.read().decode("utf-8", errors="replace")
                if sys.stdout:
                    print(message, flush=True)
                launch.check_returncode()
            if not healthy():
                raise RuntimeError("Model server health check failed")
        if stop.exists():
            return 0
        if args.ui or args.desktop:
            ui = ROOT/"frontend/src-tauri/target/release/friday.exe"
            if not ui.is_file():
                raise FileNotFoundError("Build the Tauri release first")
            ui_process = subprocess.Popen([str(ui)], cwd=ROOT, env=dict(os.environ, LENA_DATA_DIR=str(settings.DATA_DIR.resolve())))
        while True:
            if stop.exists():
                return 0
            os.environ.update(LLM_DISPLAY_NAME=brain["display"], LENA_MODEL_FILE=brain["model"],
                              LENA_MANAGED_MODEL="1" if server else "0",
                              LENA_MMPROJ=brain.get("projector", original_projector))
            hot = models_api.control() / "switch.json"
            hot.unlink(missing_ok=True)
            os.environ["LENA_HOT_SWITCH"] = "1"
            child = subprocess.Popen([sys.executable,"backend/main.py","--mode",args.mode],
                                     cwd=ROOT,env=dict(os.environ,
                                              LENA_SUPERVISOR=str(os.getpid()),PYTHONUTF8="1"))
            try:
                while child.poll() is None:
                    if server is not None and hot.exists():
                        try:
                            req = json.loads(hot.read_bytes())
                            if req.get("pid") != str(os.getpid()):
                                continue
                            models_api.save_choice("pending.json",req["id"])
                            server,brain = switch(server,brain,stop)
                            atomic(hot.with_name("result.json"),json.dumps(dict(
                                token=req["token"],model=brain["model"],display=brain["display"],
                                projector=brain.get("projector",original_projector),
                                notice=os.getenv("LENA_MODEL_NOTICE",""))).encode())
                        except (KeyError,ValueError,TypeError):
                            log("Invalid model switch request.")
                        finally:
                            hot.unlink(missing_ok=True)
                    time.sleep(.25)
                code = child.returncode
            except KeyboardInterrupt:
                # Console Ctrl+C also reaches the backend, which drains its queues.
                child.wait()
                return 0
            if code == 0 or stop.exists():
                return 0
            if code == 75:
                log("Requested restart")
                if server is not None and (models_api.control() / "pending.json").exists():
                    server, brain = switch(server, brain, stop)
                continue
            wait = delay(crashes,time.monotonic())
            log(f"Backend exit {code}. " + (f"Restart in {wait}s" if wait else "Restart budget exhausted"))
            if wait is None:
                return 1
            time.sleep(wait)
    except Exception as exc:
        log(f"Startup failed: {type(exc).__name__}")
        raise
    finally:
        try:
            if ui_process and (args.desktop or stop.exists()) and ui_process.poll() is None:
                ui_process.terminate()
            if server and server.poll() is None:
                server.terminate()
                server.wait(timeout=10)
        finally:
            stop.unlink(missing_ok=True)
            lock.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["voice","text"], default="voice")
    parser.add_argument("--restart", action="store_true")
    parser.add_argument("--ui", action="store_true")
    parser.add_argument("--desktop", action="store_true")
    parser.add_argument("--stop", action="store_true")
    sys.exit(run(parser.parse_args()))
