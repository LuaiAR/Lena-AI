"""Shared direct-edit policy. Command warnings are advisory."""
import re
import os
import shutil
from datetime import datetime
from threading import Lock
from core.config import settings
from pathlib import Path
from .trust import manifest

BACKEND = Path(__file__).resolve().parents[1]
PROTECTED = (
    "skills/social.py", "social/manager.py", "social/providers.py", "social/oauth.py", "social/hub.py", "social/hub_mcp.py", "social/panel.py", "social/__init__.py", "social/media.py",
    "skills/vision.py","skills/local_vision.py","skills/adaptation.py","skills/globe.py","skills/cards.py","skills/addons.py","agent/profiles.py","bridge/model_catalog.py","agent/intent.py","core/owner_api.py", "skills/desktop.py", "agent/missions.py", "agent/owner.py", "agent/ambient.py", "agent/follow_through.py",
    "agent/session_summary.py", "skills/desktop_uia.py", "skills/self_dev.py",
    "agent/control_plane.py","mobile/social.py","mobile/gateway.py","mobile/desktop.py","mobile/decision.py","mobile/phone_actions.py","mobile/routes.py","mobile/launcher.py","mobile/social_access.py","mobile/phone_access.py","agent/local_writer.py","agent/post_reviews.py",
    "bridge/activity.py",
    "core/controls.py",
    "skills/installed_apps.py", "agent/work_scope.py",
    "skills/mcp_client.py", "agent/background.py", "core/turns_db.py", "agent/summarizer.py", "memory/long_term.py", "memory/short_term.py", "voice/english.py", "resources.py", "resources/__init__.py", "resources/monitor.py", "resources/context.py",
    "agent/code_feedback.py", "agent/scheduling.py", "agent/verification.py", "agent/planning.py", "agent/execution.py", "skills/engine.py", "skills/custom/__init__.py",
    "skills/policy.py", "skills/journal.py", "skills/approval.py", "skills/registry.py", "skills/base.py",
    "skills/self_maintain.py", "skills/trust.py", "skills/protection.py",
    "skills/file_tools.py", "skills/processes.py", "skills/system.py", "skills/files.py", "skills/coding.py", "skills/__init__.py",
    "core/config.py", "agent/orchestrator.py", "skills/rules_skill.py", "rules.py",
    "agent/local_brain.py", "bridge/decisions.py", "bridge/brief.py", "bridge/signals.py", "bridge/graph.py", "bridge/snapshots.py",
    "knowledge/watch.py", "main.py", "bridge/server.py",
    "knowledge.py", "knowledge/__init__.py", "knowledge/store.py", "knowledge/importer.py",
    "skills/knowledge_skill.py",
    "evals.py", "evals/run.py", "evals/manage.py", "evals/__init__.py",
    "experience.py", "experience/__init__.py", "experience/store.py", "experience/capture.py",
    "experience/review.py", "skills/experience_skill.py",
    "tasks.py", "tasks/__init__.py", "tasks/store.py", "skills/tasks_skill.py",
    "rules/__init__.py", "rules/engine.py", "rules/store.py", "rules/manage.py",
)


def check_edit(path):
    target = path.resolve()
    if ":" in str(target)[len(target.anchor):] or target.name.endswith((" ", ".")):
        raise PermissionError("Ambiguous path refused")
    folders = (settings.DATA_DIR / "neural_cards", settings.DATA_DIR / "model_control", settings.DATA_DIR / "post_reviews", settings.DATA_DIR / "autonomy", BACKEND / "social", settings.DATA_DIR / "social", BACKEND / "quant", settings.DATA_DIR / "quant", BACKEND / "resources", settings.DATA_DIR / "resources",
               BACKEND / "skills/custom", settings.DATA_DIR / "skills",
               BACKEND / "knowledge", settings.DATA_DIR / "knowledge",
               BACKEND / "evals", settings.DATA_DIR / "evals",
               BACKEND / "experience", settings.DATA_DIR / "experience",
               BACKEND / "rules", settings.DATA_DIR / "rules",
               BACKEND / "tasks", settings.DATA_DIR / "tasks")
    if os.getenv("LOCALAPPDATA"):
        folders += (Path(os.environ["LOCALAPPDATA"]) / "LenaMobile",Path(os.environ["LOCALAPPDATA"]) / "LenaAddons")
    for folder in folders:
        guard = folder.resolve()
        if target == guard or guard in target.parents or target in guard.parents:
            raise PermissionError(f"Protected path refused: {target}")
    if target.is_file() and target.stat().st_nlink > 1:
        for folder in folders:
            if any(item.is_file() and target.samefile(item) for item in folder.rglob("*")):
                raise PermissionError(f"Protected path refused: {target}")
    guards = [settings.BASE_DIR / "Owner Control.cmd", settings.BASE_DIR / "Phone Social Access.cmd", settings.DATA_DIR / "verifications.json", settings.BASE_DIR / "Social Manager.cmd", settings.DATA_DIR / "lena.lock", settings.DATA_DIR / "lena.restart", settings.DATA_DIR / "lena.stop",
              settings.BASE_DIR / "scripts/supervise.py", settings.BASE_DIR / "scripts/start_llama.ps1",
              settings.BASE_DIR / "scripts/start_lena.ps1", settings.DATA_DIR / "scheduled.json",
              settings.DATA_DIR / "mcp_servers.json", settings.DATA_DIR / "bridge_token", manifest(), settings.DATA_DIR / "journal.jsonl", settings.DATA_DIR / "policy.json"]
    guards.extend(settings.DATA_DIR / ("turns.sqlite" + suffix) for suffix in ("", "-wal", "-shm"))
    for item in [BACKEND / name for name in PROTECTED] + guards:
        guard = item.resolve()
        if target == guard or target in guard.parents or (target.exists() and guard.exists() and target.samefile(guard)):
            raise PermissionError(f"Protected path refused: {target}")


def warning_needed(arguments):
    text = re.sub(r"[\\/]+", "/", str(arguments).casefold())
    return any(name in text for name in ("skills/custom", "skills.custom", manifest().name,
                                         "data/skills", "skills/manifests", "skills/versions",
                                         "watched_folders.json", "knowledge/", "data/knowledge", "knowledge.db",
                                         "evals/", "data/evals", "perf_baseline.json", "evals.manage",
                                         "experience/", "data/experience", "experiences.json", "experience.review",
                                         "tasks/", "data/tasks", "backend/tasks", "tasks.json",
                                         "rules/", "data/rules", "backend/rules", "rules.json", "rules.manage",
                                         *(Path(p).name for p in PROTECTED)))


_storage_lock = Lock()


def destination(folder, name):
    directory = settings.DATA_DIR / folder
    directory.mkdir(parents=True, exist_ok=True)
    if directory.resolve() != settings.DATA_DIR.resolve() / folder:
        raise PermissionError("Linked storage directory refused")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    result = directory / f"{stamp}_{name}"
    index = 0
    while result.exists() or result.is_symlink():
        index += 1
        result = directory / f"{stamp}_{index}_{name}"
    return result


def write_with_backup(path, content, *, exact=False):
    with _storage_lock:
        check_edit(path)
        backup = None
        if path.is_file():
            backup = destination("backups", path.name + ".bak")
            with path.open("rb") as src, backup.open("xb") as dst:
                shutil.copyfileobj(src, dst)
            shutil.copystat(path, backup)
        path.write_text(content, encoding="utf-8", newline="" if exact else None)
        expected = content.encode("utf-8") if exact else content.replace("\n", os.linesep).encode("utf-8")
        with path.open("rb") as written:
            if written.read(len(expected) + 1) != expected:
                raise OSError("File contents did not match after writing.")


        from .journal import record, prune
        record("edit" if exact else "write", path, backup_path=backup)
        if backup:
            prune(path.name)
        return backup


def trash(path):
    with _storage_lock:
        target = destination("trash", path.name)
        if path in target.parents:
            raise ValueError("Cannot trash the storage directory or its ancestors")
        shutil.move(str(path), str(target))
        from .journal import record
        record("delete", path, trash_path=target)
        return target


def sensitive(path):
    path = Path(path).expanduser()
    parts = [part.lower().rstrip(" .") for part in path.parts]
    if (path.is_relative_to(settings.DATA_DIR / "knowledge") or ("data", "knowledge") in zip(parts, parts[1:])
            or path.is_relative_to(settings.DATA_DIR / "evals") or ("data", "evals") in zip(parts, parts[1:])):
        return True
    if (path.is_relative_to(settings.DATA_DIR / "experience") or ("data", "experience") in zip(parts, parts[1:])
            or path.is_relative_to(BACKEND / "experience") or path == BACKEND / "skills/experience_skill.py"):
        return True
    if (path.is_relative_to(settings.DATA_DIR / "tasks") or ("data", "tasks") in zip(parts, parts[1:])
            or path.is_relative_to(BACKEND / "tasks") or path == BACKEND / "skills/tasks_skill.py"):
        return True
    if path.is_relative_to(settings.MEMORY_DIR) or ("data", "memory") in zip(parts, parts[1:]):
        return True
    return credential(path)


def credential(path):
    parts = [part.lower().rstrip(" .") for part in Path(path).parts]
    return any(
        part in {"mcp_servers.json", "bridge_token", ".ssh", ".aws", ".gnupg", ".azure", ".kube", ".netrc", ".git-credentials",
                 "login data", "cookies", "local state", "logins.json", "key4.db"}
        or part.startswith((".env", "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa",
                            "credentials", "secrets", "passwords"))
        or part.endswith((".pem", ".key", ".pfx", ".p12", ".ppk", ".kdbx"))
        for part in parts)
