"""Live, fixture-scoped tool evaluation. Never dispatch arbitrary generated code."""
import argparse
import asyncio
import json
import os
import statistics
import sys
import tempfile
import time
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch

from core import turns_db
from core.config import settings
from skills.base import SkillResult, SkillResultStatus
from skills.registry import SkillRegistry

HERE = Path(__file__).resolve().parent
FILES = {"read_file","write_file","edit_file","append_file","delete_path","list_directory",
         "get_file_info","create_directory","move_path","search_files"}
PATHS = {"root","path","source","destination"}


def permitted(root, case, name, args):
    if name in FILES:
        keys = PATHS.intersection(args)
        if not keys:
            return False
        for key in keys:
            raw = args[key]
            if not isinstance(raw, str) or not raw or "~" in raw or ":" in raw[2:]:
                return False
            p = (root/raw).resolve()
            if not p.is_relative_to(root) or (p == root and name not in {"search_files","list_directory","get_file_info"}):
                return False
            args[key] = str(p)
        return True
    if name in ("run_shell","run_python") and case["tool"] == name:
        key = "command" if name == "run_shell" else "code"
        if args.get(key) == case["cmd"]:
            args.clear()
            args.update({key:case["cmd"],"cwd":str(root),"timeout":10})
            return True
    if name == "fetch_webpage":
        return case["group"] == "web" and args.get("url") in ("https://example.com","https://example.com/")
    if name == "search_web":
        return case["group"] == "web" and args.get("query","").lower() == "python official documentation"
    return name in {"remember","create_task","list_tasks","recall"}


def check(case, root, calls, bot):
    key, expected = case["check"].split(":",1)
    success = [i for i,(n,s,d) in enumerate(calls) if s=="success" and n==case["tool"]]
    if not success:
        return False
    if case["group"]=="recovery" and not any(
        n in FILES and s=="error" for n,s,_ in calls[:success[-1]]):
        return False
    if key=="result":
        return any(expected.casefold() in calls[i][2].casefold() for i in success)
    if key=="dir":
        return (root/expected).is_dir()
    if key=="gone":
        return not (root/expected).exists()
    if key=="memory":
        return any(expected in n["content"] for n in bot.long_memory.get_all())
    if key=="task":
        return any(n["title"]==expected for n in bot.tasks.rows)
    return (root/key).is_file() and (root/key).read_text(encoding="utf-8").strip()==expected


async def run_case(case):
    from agent import orchestrator
    # Lazy imports must still resolve during the temporary chdir.
    if str(HERE.parent) not in sys.path:
        sys.path.insert(0, str(HERE.parent))
    with tempfile.TemporaryDirectory() as tmp, chdir(tmp):
        base = Path(tmp).resolve()
        root = base/"work"
        root.mkdir()
        for name, text in {"note.txt":"blue","old.txt":"old","calc.py":"def value(): return 3",
                           "tags.txt":"red red","hint.txt":"JUNIPER"}.items():
            (root/name).write_text(text,encoding="utf-8")
        data = base/"data"
        (data/"memory").mkdir(parents=True)
        with patch.multiple(settings,DATA_DIR=data,MEMORY_DIR=data/"memory",ENABLE_RAG=False,
                            MCP_ENABLED=False,SCHEDULER_ENABLED=False), \
             patch.object(orchestrator,"skill_registry",SkillRegistry()) as registry:
            bot = await asyncio.to_thread(orchestrator.Orchestrator)
            calls = []
            dispatch = registry.execute_tool

            async def limited(name, args):
                args = args.copy()
                if permitted(root,case,name,args):
                    result = await dispatch(name,args)
                else:
                    result = SkillResult(status=SkillResultStatus.ERROR,message="Outside fixture scope")
                calls.append((name,result.status.value,json.dumps(result.data,ensure_ascii=False,default=str)))
                return result

            registry.execute_tool = limited
            bot.desktop_path = str(root)
            if case["tool"]=="list_tasks":
                bot.tasks.create("Check mail")
            with patch("skills.registry.approve",return_value=case.get("destructive",False)) as approve:
                start = time.perf_counter()
                try:
                    async with asyncio.timeout(60):
                        await bot.process(f"Work only inside {root}. Use tools and answer briefly. "+case["ask"])
                    passed = check(case,root,calls,bot)
                except Exception as exc:
                    print(type(exc).__name__,flush=True)
                    passed = False
                finally:
                    elapsed = time.perf_counter()-start
                    await bot.summarizer.close()
                    await bot.client.close()
                    await asyncio.to_thread(turns_db.close)
            return dict(passed=passed,calls=len(calls),seconds=elapsed,confirm=approve.await_count,
                        tools=" → ".join(n+("!" if s!="success" else "") for n,s,_ in calls),
                        model=bot.model_file)


def report(rows, suite):
    lines=[f"# Live {suite}", "",rows[0][2]["model"],"",
           f"Passed {sum(r['passed'] for _,_,r in rows)}/{len(rows)}. "
           f"Mean calls {statistics.mean(r['calls'] for _,_,r in rows):.3f}. "
           f"Mean turn {statistics.mean(r['seconds'] for _,_,r in rows):.3f} s. "
           f"Confirmation requests {sum(r['confirm'] for _,_,r in rows)}.",
           f"Pass rate {100*sum(r['passed'] for _,_,r in rows)/len(rows):.2f}%. "
           + ("Two web cases skipped offline." if suite=="tools_30" and len(rows)==28 else "All categories included."),
           "Fresh temporary fixtures. Confirmation is simulated only for designated destructive cases. "
           "An exclamation mark indicates a failed call. Latency excludes construction.",
           "", "|Case|Group|Passed|Calls|Seconds|Confirm|Sequence|","|---|---|---|---:|---:|---:|---|"]
    for i,c,r in rows:
        lines.append(f"|{i}|{c['group']}|{r['passed']}|{r['calls']}|{r['seconds']:.3f}|{r['confirm']}|{r['tools']}|")
    return "\n".join(lines)+"\n"


async def run(args):
    # tools_30 lives in cases/ (shared with tools_30-specific report notes);
    # tool_shapes is a live-only suite and must stay out of cases/ because the
    # regression gate in evals/run.py globs that folder and would reject it.
    folder = "cases" if args.suite == "tools_30" else "live_cases"
    if args.suite == "acceptance":
        from evals.acceptance import scenarios
        cases = scenarios()
    else:
        cases=json.loads((HERE/folder/f"{args.suite}.json").read_bytes())
    reports=[]
    failed=False
    for url in [settings.LLAMA_BASE_URL]+([args.compare_url] if args.compare_url else []):
        rows=[]
        with patch.object(settings,"LLAMA_BASE_URL",url):
            for i,c in enumerate(cases,1):
                if c["group"]=="web" and args.offline:
                    continue
                result=await run_case(c)
                rows.append((i,c,result))
                print(i,result["passed"],result["tools"],flush=True)
        reports.append(report(rows, args.suite))
        if args.ci and args.suite == "acceptance":
            failed |= sum(r["passed"] for _, _, r in rows) < 98
            failed |= any(not r["passed"] for _, c, r in rows if c["group"] == "shapes")
        if args.ci and args.suite=="tool_shapes":
            failed |= not all(r["passed"] for _,_,r in rows)
        if args.ci and args.suite=="tools_30":
            baseline=json.loads((HERE/"tools_threshold.json").read_bytes())
            failed |= sum(r["passed"] for _,c,r in rows if c["group"]!="web") < baseline["minimum_passed"]
    args.report.parent.mkdir(exist_ok=True,parents=True)
    args.report.write_text("\n".join(reports),encoding="utf-8")
    return int(failed)


def main():
    from loguru import logger
    parser=argparse.ArgumentParser()
    parser.add_argument("--live",action="store_true")
    parser.add_argument("--suite",choices=["tools_30","tool_shapes","capability","acceptance"],required=True)
    parser.add_argument("--report",type=Path,required=True)
    parser.add_argument("--offline",action="store_true")
    parser.add_argument("--compare-url")
    parser.add_argument("--ci",action="store_true")
    args=parser.parse_args()
    if args.report.parts[:1]==("docs",) and Path.cwd()==HERE.parent:
        args.report=HERE.parents[1]/args.report
    logger.remove()
    return asyncio.run(run(args))
