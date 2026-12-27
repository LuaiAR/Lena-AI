"""Reviewed custom skills. Startup registers data-only proxies."""
import ast
import json
import re
import sys
import types
from copy import deepcopy
from pathlib import Path
from uuid import uuid4
from threading import RLock

_stats_lock = RLock()

from loguru import logger
from core.config import settings
from rules.store import atomic, writer
from . import trust
from .base import BaseSkill, SkillResult, SkillResultStatus as Status

FIELDS = "name description triggers required_tools permissions inputs steps expected_outputs validation failure_handling".split()
REVIEW = ("create_skill", "trust_custom_skill", "rollback_skill", "test_skill")


def root():
    return settings.DATA_DIR / "skills"


def encoded(value):
    return json.dumps(value, indent=2, allow_nan=False).encode()


def manifest(name):
    path = root() / "manifests" / (name + ".json")
    return json.loads(path.read_bytes()) if path.exists() else None


def warnings(source):
    tree = ast.parse(source)
    compile(tree, "<skill>", "exec")
    flags, aliases = set(), {}
    risky = {"subprocess", "socket", "ctypes", "importlib", "requests", "httpx", "urllib",
             "aiohttp", "http", "ftplib", "smtplib", "websockets", "paramiko", "urllib3"}
    for node in ast.walk(tree):
        if isinstance(node, (ast.ImportFrom, ast.Import)):
            for item in node.names:
                module = (node.module or "") + "." + item.name if isinstance(node, ast.ImportFrom) else item.name
                aliases[item.asname or item.name] = module
                if module.split(".")[0] in risky:
                    flags.add(module)
        if not isinstance(node, ast.Call):
            continue
        name = ast.unparse(node.func)
        first = name.split(".")[0]
        name = aliases.get(first, first) + name[len(first):]
        suffix = name.split(".")[-1]
        if suffix in ("eval", "exec", "__import__") or name == "os.system" or name.split(".")[0] in risky:
            flags.add(name)
        if suffix in ("open", "write", "write_text", "write_bytes", "mkdir", "rename", "replace",
                      "unlink", "remove", "move", "copy", "copy2", "rmtree", "touch"):
            args = node.args
            path = args[0] if args else None
            if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Call):
                base = node.func.value
                path = base.args[0] if base.args else None
            elif suffix in ("write_text", "write_bytes", "write"):
                path = None
            if suffix == "open":
                mode = next((kw.value for kw in node.keywords if kw.arg == "mode"),
                            args[1] if len(args) > 1 else None)
                if name == "open" and (mode is None or isinstance(mode, ast.Constant) and mode.value in ("r", "rb", "rt")):
                    continue
            if not (isinstance(path, ast.Constant) and isinstance(path.value, str)
                    and Path(path.value).resolve().is_relative_to(settings.DATA_DIR.resolve())):
                flags.add("Potential write outside data/")
    return sorted(flags)


def validate(m, name):
    if not isinstance(m, dict) or set(m) != set(FIELDS) or m["name"] != name:
        raise ValueError("Manifest required with matching name and fields: " + ", ".join(FIELDS))
    for key in ("description", "failure_handling"):
        if not isinstance(m[key], str) or not m[key].strip():
            raise ValueError("Missing " + key)
    for key in ("triggers", "required_tools", "permissions", "steps", "expected_outputs"):
        if not isinstance(m[key], list) or not all(isinstance(s, str) and s.strip() for s in m[key]):
            raise ValueError("Expected string list: " + key)
    if not isinstance(m["inputs"], (dict, list)) or not isinstance(m["validation"], list):
        raise ValueError("Invalid inputs or validation")
    for case in m["validation"]:
        if (not isinstance(case, dict) or not isinstance(case.get("tool"), str)
                or not isinstance(case.get("arguments"), dict) or case.get("expect") not in [s.value for s in Status]):
            raise ValueError("Validation requires tool, arguments and expected status in expect")
    encoded(m)


def prepare(tool, args, path, source):
    name = path.stem
    active = manifest(name)
    folder = root() / "versions" / name
    if tool == "rollback_skill":
        version = args.get("version")
        if type(version) is not int or version < 1 or not active or version >= active["version"]:
            raise ValueError("Select an earlier version")
        saved = json.loads((folder / f"v{version}.json").read_bytes())
        source = (folder / f"v{version}.py").read_bytes()
        if trust.digest(source) != saved["hash"]:
            raise ValueError("Version hash mismatch")
        m = {key: saved[key] for key in FIELDS}
    elif tool == "create_skill":
        m = deepcopy(args.get("manifest"))
        if path.exists() and not active:
            raise ValueError("Trust the existing skill before updating")
    elif tool == "test_skill":
        if not active or active["hash"] != trust.digest(source) or trust.entries().get(path.name) != active["hash"]:
            raise ValueError("Only active trusted versions can be tested")
        m = {key: active[key] for key in FIELDS}
    else:
        m = args.get("manifest") or dict(name=name, description="Existing local skill", triggers=[],
            required_tools=[], permissions=[], inputs={}, steps=[], expected_outputs=[], validation=[],
            failure_handling="Report errors")
    validate(m, name)
    flags = warnings(source)
    triggers = {t.casefold() for t in m["triggers"]}
    for file in (root() / "manifests").glob("*.json"):
        if file.stem != name:
            other = {t.casefold() for t in manifest(file.stem)["triggers"]}
            if triggers and other and len(triggers & other) / min(len(triggers), len(other)) >= .7:
                flags.append("Trigger overlap with " + file.stem)
    old = trust.digest(path.read_bytes()) if path.exists() else None
    if active and tool != "trust_custom_skill" and old != active["hash"]:
        raise ValueError("Active source changed. Review trust first.")
    n = max([int(f.stem[1:]) for f in folder.glob("v*.py") if f.stem[1:].isdigit()] + [0]) + 1
    m = dict(m, hash=trust.digest(source), version=active["version"] if tool == "test_skill" else n)
    return dict(args, path=str(path), code=source.decode("utf8"), sha256=m["hash"], manifest=m,
                previous_hash=old, warnings=flags), source


def instantiate(path, source):
    name = "skills.custom." + path.stem
    module = types.ModuleType(name)
    module.__file__ = str(path)
    previous = sys.modules.get(name)
    sys.modules[name] = module
    try:
        exec(compile(source, str(path), "exec"), module.__dict__)
        classes = [cls for cls in vars(module).values() if isinstance(cls, type)
                   and cls.__module__ == name and issubclass(cls, BaseSkill)]
        if len(classes) != 1:
            raise ValueError("Expected one local BaseSkill subclass")
        return classes[0]()
    finally:
        if previous is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = previous


class ReviewedSkill(BaseSkill):
    def __init__(self, path, m, instance=None):
        super().__init__()
        self.path, self.manifest, self.instance = path, m, instance
        self.name, self.description = m["name"], m["description"]
        self.triggers = m["triggers"]

    def get_tools(self):
        return deepcopy(self.manifest["tools"])

    async def execute(self, tool, arguments):
        source = self.path.read_bytes()
        verify(self.path, source, self.manifest)
        if self.instance is None:
            self.instance = instantiate(self.path, source)
        return await self.instance.execute(tool, arguments)


def verify(path, source, m):
    if not m or m["hash"] != trust.digest(source) or trust.entries().get(path.name) != m["hash"]:
        raise ValueError("Skipped untrusted or modified custom skill")


async def activate(tool, path, source, review, registry):
    m = deepcopy(review["manifest"])
    if trust.digest(source) != m["hash"]:
        raise ValueError("Source changed during review")
    instance = instantiate(path, source)
    if instance.name != m["name"]:
        raise ValueError("Class and manifest names must match")
    m["tools"] = instance.get_tools()
    names = [t["function"]["name"] for t in m["tools"]]
    if len(names) != len(set(names)) or any(registry.get_skill_for_tool(n) and
            registry.get_skill_for_tool(n).name != m["name"] for n in names):
        raise ValueError("Duplicate tool name")
    encoded(m)
    for case in m["validation"]:
        if case["tool"] not in names:
            raise ValueError("Unknown validation tool")
        result = await instance.execute(case["tool"], deepcopy(case["arguments"]))
        if result.status.value != case["expect"] or ("data" in case and result.data != case["data"]):
            raise ValueError("Skill validation failed")
    if tool == "test_skill":
        return SkillResult(status=Status.SUCCESS, message=f"Passed {len(m['validation'])} validation cases")

    def commit():
        with writer(root()):
            old = path.read_bytes() if path.exists() else None
            if (trust.digest(old) if old is not None else None) != review["previous_hash"]:
                raise ValueError("Active version changed during approval")
            folder = root() / "versions" / path.stem
            folder.mkdir(exist_ok=True, parents=True)
            base = folder / ("v" + str(m["version"]))
            for ext, blob in ((".py", source), (".json", encoded(m))):
                with base.with_suffix(ext).open("xb") as out:
                    out.write(blob)
            dest = root() / "manifests" / (path.stem + ".json")
            dest.parent.mkdir(exist_ok=True)
            path.parent.mkdir(exist_ok=True)
            prior = dest.read_bytes() if dest.exists() else None
            try:
                if old != source:
                    atomic(path, source)
                atomic(dest, encoded(m))
                trust.record(path.name, source)
            except Exception:
                for file, data in ((path, old), (dest, prior)):
                    if data is None:
                        file.unlink(missing_ok=True)
                    else:
                        atomic(file, data)
                raise

    if not registry._register(ReviewedSkill(path, m, instance), commit):
        raise ValueError("Registration conflict")
    return SkillResult(status=Status.SUCCESS, message=f"Activated {path.stem} v{m['version']}",
                       data={"skill": path.stem, "file": str(path), "active_skills": registry.list_skills()})


def propose(data, sequence, description="Repeated workflow"):
    if not isinstance(sequence, list) or len(sequence) < 2 or not all(
            isinstance(s, str) and re.fullmatch(r"[\w.-]{1,100}", s) for s in sequence):
        raise ValueError("Provide at least two tool names")
    folder = data / "skills/proposals"
    folder.mkdir(parents=True, exist_ok=True)
    key = trust.digest(encoded(sequence))
    path = folder / (key + ".json")
    if not path.exists():
        with path.open("xb") as out:
            out.write(encoded(dict(status="pending", tools=sequence, description=description)))
    return key


def track(data, name=None, success=False, sequence=None):
    from core.write_behind import writes
    if sequence is not None:
        writes.submit(_sequences, data, list(sequence))
    else:
        writes.submit(_outcomes, data, (name, success))


def _sequences(data, batch):
    folder = data / "skills"
    with _stats_lock:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "usage.jsonl"
        lines = path.read_bytes().splitlines() if path.exists() else []
        for sequence in batch:
            line = json.dumps(sequence).encode()
            lines.append(line)
            if len(lines) > 5000:
                atomic(folder / ("usage-" + uuid4().hex + ".jsonl"), b"\n".join(lines[:2500])+b"\n")
                lines = lines[2500:]
            if len(sequence) >= 2 and lines.count(line) >= 3:
                propose(data, sequence)
        atomic(path, b"\n".join(lines)+b"\n")


def _outcomes(data, batch):
    folder = data / "skills"
    with _stats_lock:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "outcomes.json"
        rows = json.loads(path.read_bytes()) if path.exists() else {}
        for name, success in batch:
            row = rows.setdefault(name, dict(success=0, failure=0))
            row["success" if success else "failure"] += 1
            total = row["success"] + row["failure"]
            row["review"] = total >= 5 and row["failure"] * 2 > total
        atomic(path, encoded(rows))
