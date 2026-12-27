"""Effect classification. Resolve paths and load operator policy before deciding."""

import ast
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from core.config import settings

from .protection import credential, sensitive, warning_needed


@dataclass(frozen=True)
class Decision:
    action: Literal["allow", "confirm"]
    reason: str
    scope_key: str | None = None


SELF = {
    "patch_own_file",
    "rollback_file",
    "restart_self",
    "create_skill",
    "trust_custom_skill",
    "rollback_skill",
    "test_skill",
}
SHELL = {"start_process", "run_shell", "run_command", "run_python"}
MOVES = {"move_path", "move_matching_files"}
WRITES = {"write_file", "write_code_file", "edit_file"}
READS = {"edit_file", "append_file", "read_file", "get_file_info", "list_directory", "import_knowledge"}
# Opaque execution and external submission cannot inherit a session grant.
OWNER_ONCE = SHELL | SELF | {
    "learn_skill", "create_card", "select_local_model", "enable_addon", "disable_addon", "install_addon", "open_addon", "manage_addon", "profile_change", "open_app_or_url", "switch_model", "desktop_click", "desktop_type", "desktop_keys", "press_hotkey",
    "mouse_click", "type_text", "use_mcp", "analyze_screen", "take_screenshot",
}
EXTERNAL = re.compile(
    r"(?i)\b(?:subscribe|upgrade plan|checkout|check out|pay|purchase|buy|donate|"
    r"transfer|place order|send|publish|submit|boost post|ad spend|post now|confirm order)\b"
)


def owner_reason(tool, args):
    if tool=="learn_skill":
        return "Review the proposed reusable procedure. Saving it grants no permissions."
    if tool=="select_local_model":
        return "Review the model change before loading local weights."
    if tool in ("enable_addon","disable_addon","install_addon","open_addon"):
        return "Review the GitHub source or external application. Starting an app executes third-party code."
    if tool in ("run_command", "run_shell") and re.fullmatch(
        r"echo [A-Za-z0-9 _-]{1,120}", str(args.get("command", "")), re.I
    ):
        return None
    if tool in SHELL:
        return "Review this executable action once. It can affect files or external services."
    if tool in {"mouse_click", "press_hotkey", "type_text"}:
        return "Confirm this raw desktop input. It may submit or change data."
    if tool == "open_app_or_url":
        target = str(args.get("target", ""))
        if target.lower().startswith(("https:", "http:", "www.")) or (
            ":" in target and not re.match(r"(?i)^(?:[a-z]:[\\/]|resolve:)", target)
        ):
            return "Review this external destination before opening."
    if tool == "use_mcp":
        return "Review the external tool and its arguments for this call."
    if re.search(r"(?:^|_)(?:send|publish|purchase|pay|checkout|transfer|submit|order)(?:_|$)", tool):
        return "Confirm the exact external action."
    return None


CONDITIONAL = OWNER_ONCE | SELF | SHELL | MOVES | WRITES | READS | {"delete_path", "kill_process", "use_mcp"}
DESTRUCTIVE = re.compile(
    r"(?i)\b(?:rm|del|erase|rmdir|rd|remove-item|ri|rmtree|format|diskpart|mkfs|shutdown|"
    r"restart-computer|stop-computer|taskkill|stop-process|bcdedit|encodedcommand|"
    r"dd\b[^\n]*\bof\s*=|reg(?:\.exe)?\s+delete|git\s+(?:reset\b.*--hard|clean\b.*-[a-z]*f[a-z]*|push\b.*(?:--force|-f))|"
    r"(?:pip\d*|winget|choco|npm)\s+uninstall|schtasks\s+/delete|net\s+user|cipher\s+/w)\b"
    r"|\. *(?:remove|unlink|rmdir|removedirs|rmtree)\s*\(|\bdd\b.*\bof\s*="
)


def extensions():
    try:
        values = json.loads((settings.DATA_DIR / "policy.json").read_bytes())[
            "destructive_patterns"
        ]
        if not isinstance(values, list):
            raise ValueError
        return tuple(re.compile(x, re.I) for x in values)
    except FileNotFoundError:
        return ()
    except (ValueError, KeyError, TypeError, re.error, OSError):
        return (re.compile(".*"),)  # Fail closed on invalid operator configuration.


def destructive(text, patterns=()):
    if DESTRUCTIVE.search(text) or any(p.search(text) for p in patterns):
        return True
    for target in re.findall(r""">+\s*["']?([^"'|;&\n]+)""", text):
        if (
            sensitive(target.strip())
            or warning_needed({"path": target})
            or re.search(r"(?i)\\(?:windows|program files)\\", target)
        ):
            return True
    return False


def python_risk(code, patterns):
    if destructive(code, patterns):
        return True
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return False
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if ast.unparse(node.func).split(".")[-1] in {
                "remove",
                "unlink",
                "rmdir",
                "removedirs",
                "rmtree",
            }:
                return True
            strings = [
                n.value
                for n in ast.walk(node)
                if isinstance(n, ast.Constant) and isinstance(n.value, str)
            ]
            if destructive(" ".join(strings), patterns):
                return True
    return False


def decide(skill, tool, args, resolved_paths):
    paths = resolved_paths or {}
    path = paths.get("path") or args.get("path")

    def confirm(reason, target=None):
        scope = (
            f"{tool}:{os.path.normcase(str(Path(target).parent))}" if target else None
        )
        return Decision("confirm", reason, scope)

    if tool == "delete_path" and settings.CONFIRM_DELETE:
        return confirm("Move to trash", path)
    if tool in SELF and settings.CONFIRM_SELF_MODIFY:
        return confirm("Change or run Lena's own implementation")
    if (
        tool in READS
        and settings.CONFIRM_CREDENTIAL_READ
        and (paths.get("credential") or (path and credential(path)))
    ):
        return confirm("Read a credential store")
    if tool in MOVES and args.get("overwrite") and not args.get("dry_run"):
        targets = paths.get(
            "targets", [paths.get("destination") or args.get("destination")]
        )
        for dest in targets:
            if dest and os.path.exists(dest):
                return confirm("Replace existing destination", dest)
    if tool in WRITES and path and os.path.exists(path):
        size = os.path.getsize(path)
        new_size = paths.get("new_size", len(args.get("content", "").encode("utf-8")))
        if size > 1024 and new_size * 5 < size:
            return confirm("Remove over 80% of file contents", path)
    if tool == "kill_process" and not paths.get("owned"):
        return confirm("Stop an external process")
    if tool in SHELL and settings.CONFIRM_SHELL_DESTRUCTIVE:
        patterns = paths.get("patterns", ())
        if tool == "run_python":
            risk = python_risk(paths.get("source", args.get("code") or ""), patterns)
        else:
            risk = destructive(args.get("command", ""), patterns)
        if risk:
            return confirm("Potentially destructive command")
    return Decision("allow", "Routine action")
