"""Manual synthetic measurements. Does not modify the regression baseline."""
import json
import math
import statistics
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from agent.planning import route
from core import tokens
from core.config import settings
from knowledge.store import KnowledgeStore
from memory.long_term import LongTermMemory
from resources.context import trim
from rules.engine import compile_rules, decide
from rules.store import Store
from skills.coding import CodingSkill
from skills.files import FilesSkill
from skills.knowledge_skill import KnowledgeSkill
from skills.memory_skill import MemorySkill
from skills.registry import SkillRegistry
from skills.rules_skill import RulesSkill
from skills.system import SystemSkill
from skills.tasks_skill import TasksSkill


def measure(fn, count=200):
    for _ in range(5):
        fn()
    samples = []
    for _ in range(count):
        start = time.perf_counter_ns()
        fn()
        samples.append((time.perf_counter_ns() - start) / 1e6)
    return {"median_ms": round(statistics.median(samples), 5),
            "p95_ms": round(sorted(samples)[math.ceil(.95 * count)-1], 5)}


def run():
    with tempfile.TemporaryDirectory() as tmp, patch.object(settings, "MEMORY_DIR", Path(tmp)):
        root = Path(tmp)
        policy = Store(root, "fixture")
        registry = SkillRegistry(policy)
        for skill in (FilesSkill(), CodingSkill(), SystemSkill(), KnowledgeSkill(),
                      MemorySkill(None), RulesSkill(policy), TasksSkill(None)):
            registry.register(skill)
        tools = registry.get_all_tools()
        def routed():
            return route(registry, tools, "read a file", False)
        selected = routed()
        messages = [{"role": "system", "content": "s"*900}]
        for i in range(10):
            messages.extend([{"role": "user", "content": "q"*500},
                             {"role": "assistant", "content": "a"*1200}])
        # Force both history eviction and truncation at the configured context size.
        oversized = int(settings.LLM_CONTEXT_TOKENS * tokens.CHARS_PER_TOKEN)
        messages += [{"role":"user","content":"read a file"}, {"role":"tool","content":"z"*oversized}]
        def guarded():
            return trim(messages, selected, len(messages)-2)
        cases = json.loads((Path(__file__).parent / "cases/priority.json").read_bytes())
        base = cases["rules"][0]
        rules = compile_rules([dict(base, id=str(i), match={"tools":[f"fixture_{i}"]})
                               for i in range(99)] + [base])
        def check():
            return decide(rules, "pre", "fixture", "files", "read_file", {})
        records = [{"content":f"studio item number {i}", "category":"fixture"} for i in range(500)]
        (root / "long_term.json").write_text(json.dumps(records))
        memory = LongTermMemory(offline=True)
        def uncached():
            memory._cache.clear()
            return memory.search("studio 317")
        db = KnowledgeStore(root)
        try:
            db.ingest("fixture.txt", "fixture", "".join(f"studio entry sample{i}".ljust(800) for i in range(500)))
            def lookup():
                return db.search("sample317")
            trimmed = guarded()
            if (not lookup() or not uncached() or not check() or trimmed[1] != messages[-2]
                    or not trimmed[-1]["content"].endswith("[truncated]")):
                raise RuntimeError("Fixture correctness check failed")
            return dict(samples=200, warmups=5, tools_before=len(tools), tools_after=len(selected),
                        context_limit=settings.LLM_CONTEXT_TOKENS, fts5=db.fts,
                        timings={"100-rule pre-check": measure(check), "Routing across seven skills": measure(routed),
                                 "Trim oversized history and result": measure(guarded),
                                 "500-note keyword lookup, cold cache": measure(uncached),
                                 "500-note keyword lookup, cache hit": measure(lambda: memory.search("studio 317")),
                                 "500-chunk knowledge search": measure(lookup)})
        finally:
            db.close()


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
