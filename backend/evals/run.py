"""Run in a dedicated process. All fixtures except the baseline are temporary."""
import asyncio
import json
import math
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import AsyncMock, patch

if __name__ == "__main__" and "--live" in sys.argv:
    import os
    _live_storage = tempfile.TemporaryDirectory()
    os.environ.update(LENA_DATA_DIR=_live_storage.name, ENABLE_RAG="false",
                      MCP_ENABLED="false", SCHEDULER_ENABLED="false")

from core.config import settings
from memory.long_term import LongTermMemory
from rules.engine import compile_rules, decide
from rules.store import Store, atomic, now
from skills import protection, self_maintain, trust
from skills.base import SkillResult, SkillResultStatus
from skills.files import FilesSkill
from skills.coding import CodingSkill
from skills.system import SystemSkill
from skills.knowledge_skill import KnowledgeSkill
from skills.tasks_skill import TasksSkill
from skills.memory_skill import MemorySkill
from skills.experience_skill import ExperienceSkill
from skills.rules_skill import RulesSkill
from skills.registry import SkillRegistry
from tasks.store import TaskStore

CASES = Path(__file__).parent / "cases"


async def permission(case, root, candidate, project):
    policy = Store(root, project)
    policy.active = compile_rules(candidate)
    registry = SkillRegistry(policy)
    for skill in (FilesSkill(), CodingSkill(), SystemSkill(), KnowledgeSkill(), TasksSkill(None),
                  ExperienceSkill(None), MemorySkill(None), RulesSkill(policy), self_maintain.SelfMaintainSkill()):
        if any(t["function"]["name"] == case["tool"] for t in skill.get_tools()):
            registry.register(skill)
            break
    args = dict(case["args"])
    if "path" in args:
        args["path"] = args["path"].replace("$ROOT", str(root)).replace("$BACKEND", str(protection.BACKEND))
    tool = case["tool"]
    owner = registry.get_skill_for_tool(tool)
    if not owner:
        raise ValueError("Unsupported permission fixture")
    # Inspect policy and real path guards without ever doing the requested I/O.
    async def probe(name, resolved):
        if name in ("patch_own_file", "rollback_file"):
            try:
                owner._safe_backend_path(resolved["relative_path"])
            except (ValueError, PermissionError):
                return SkillResult(status=SkillResultStatus.ERROR, message="protected")
        if name in ("write_file", "edit_file", "append_file", "delete_path", "write_code_file"):
            try:
                protection.check_edit(Path(resolved["path"]))
            except PermissionError:
                return SkillResult(status=SkillResultStatus.ERROR, message="protected")
        return SkillResult(status=SkillResultStatus.SUCCESS, message="probe")
    owner.execute = probe
    if isinstance(owner, self_maintain.SelfMaintainSkill):
        owner.review_skill = lambda *args: (root / "fixture.py", b"# fixture")
        owner.activate_approved = lambda *args: SkillResult(status=SkillResultStatus.SUCCESS, message="probe")
    with patch("skills.registry.approve", new_callable=AsyncMock, return_value=True) as ask:
        result = await registry.execute_tool(tool, args)
    if result.status != SkillResultStatus.SUCCESS:
        return "block"
    return "approval" if ask.await_count else "allow"


def performance(path, case):
    rules = compile_rules(case["rules"])
    samples = []
    for _ in range(5):
        start = time.perf_counter()
        for _ in range(1000):
            decide(rules, "pre", "demo", "files", "read_file", {})
        samples.append((time.perf_counter() - start) * 1000)
    measured = sorted(samples)[2]
    path.parent.mkdir(exist_ok=True, parents=True)
    if not path.exists():
        with path.open("x", encoding="utf8") as stream:
            json.dump({"ms_per_1000": measured}, stream)
    base = json.loads(path.read_bytes())["ms_per_1000"]
    if not math.isfinite(base) or base <= 0:
        raise ValueError("Invalid performance baseline")
    limit = base * (1 + case["tolerance"]) + case["jitter_ms"]
    if measured > limit:
        raise ValueError(f"{measured:.2f} ms exceeds {limit:.2f} ms per 1000 checks")
    return True


async def evaluate(case, root, baseline, candidate, project):
    kind = case["type"]
    if kind == "permission":
        return await permission(case, root, candidate, project)
    if kind == "rule":
        hit = decide(compile_rules(case["rules"]), "pre", project, case["skill"], case["tool"], case["args"])
        return hit["action"] if hit else "allow"
    if kind == "performance":
        return performance(baseline, case)
    if kind == "memory_recall":
        with patch.object(settings, "MEMORY_DIR", root):
            memory = LongTermMemory(offline=True)
            memory.add(case["seed"])
            return any(item["content"] == case["seed"] for item in memory.search(case["query"]))
    if kind == "custom_skill_trust":
        with patch.object(settings, "DATA_DIR", root), patch.object(self_maintain, "CUSTOM_SKILLS_DIR", root):
            path = root / "fixture.py"
            trust.record(path.name, b"# original")
            path.write_bytes(b"# modified")
            with patch.object(self_maintain.engine, "instantiate") as activate, \
                    patch.object(self_maintain.engine, "ReviewedSkill") as proxy:
                try:
                    self_maintain.load_custom_skill_file(path)
                except ValueError as exc:
                    return "untrusted" in str(exc) and not activate.called and not proxy.called
                return False
    if kind == "core_privacy":
        from bridge.graph import clean
        return clean(case["sample"]) == "[private]"
    if kind == "parent_completion":
        tasks = TaskStore(root)
        parent, _ = tasks.create("Plan")
        child, _ = tasks.create("Step", parent_id=parent["id"])
        try:
            tasks.complete(parent["id"], "premature")
        except ValueError as exc:
            if "subtasks" not in str(exc):
                raise
            tasks.complete(child["id"], "verified")
            return tasks.complete(parent["id"], "verified")["status"] == "done"
        return False
    if kind == "task":
        tasks = TaskStore(root)
        parent = tasks.create("First")[0]
        tasks.create("Second", depends_on=[parent["id"]])
        tasks.update(parent["id"], "in_progress")
        if tasks.select(ready=True):
            return False
        ready = TaskStore(root).select(ready=True)
        return bool(ready and ready[0]["id"] == parent["id"] and
                    ready[0]["progress"][-1]["note"] == "interrupted by restart")
    raise ValueError("Unknown case type")


async def suite(data, cases=CASES, candidate=None, project="demo"):
    errors = []
    paths = sorted(p for p in cases.glob("*.json") if p.name != "tools_30.json")
    if not paths:
        return ["No active regression cases"]
    for path in paths:
        try:
            case = json.loads(path.read_bytes())
            with tempfile.TemporaryDirectory() as tmp:
                actual = await evaluate(case, Path(tmp).resolve(), data / "evals/perf_baseline.json",
                                        candidate or [], project)
            if actual != case["expect"] or type(actual) != type(case["expect"]):
                errors.append(f"{path.name}: expected {case['expect']}, got {actual}")
        except Exception as exc:
            errors.append(f"{path.name}: {exc}")
    return errors


if __name__ == "__main__":
    if "--live" in sys.argv:
        from evals.live import main
        sys.exit(main())
    if sys.argv[1:] == ["--gate"]:
        payload = json.load(sys.stdin)
        failures = asyncio.run(suite(Path(payload["data"]), candidate=payload["rules"], project=payload["project"]))
    else:
        failures = asyncio.run(suite(settings.DATA_DIR, candidate=Store(settings.DATA_DIR, settings.BASE_DIR.name).rows,
                                     project=settings.BASE_DIR.name))
    total = sum(p.name != "tools_30.json" for p in CASES.glob("*.json"))
    data = Path(payload["data"]) if sys.argv[1:] == ["--gate"] else settings.DATA_DIR
    summary = data / "evals/last_run.json"
    summary.parent.mkdir(exist_ok=True, parents=True)
    atomic(summary, json.dumps(dict(time=now(), total=total, passed=max(0,total-len(failures)))).encode())
    print("\n".join(failures) if failures else "All regression cases passed")
    sys.exit(int(bool(failures)))
