"""Human-only case review and isolated activation gate."""
import argparse
import asyncio
import json
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

from core.config import settings
from experience.store import ExperienceStore, active
from skills.approval import approve

CASES = Path(__file__).parent / "cases"


def propose_regression_case(store, key, case):
    store.refresh()
    row = next((r for r in store.rows if r["id"] == key and r["approval"] == "approved" and active(r)), None)
    if not row or not isinstance(case, dict) or not {"type", "expect"} <= case.keys():
        raise ValueError("An approved experience and a JSON test specification are required")
    folder = store.root.parent / "evals/pending"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (uuid4().hex + ".json")
    with path.open("x", encoding="utf8") as out:
        json.dump(dict(case, experience_id=key), out, indent=2, allow_nan=False)
    return path


async def promote(store, name, cases=CASES):
    folder = store.root.parent / "evals/pending"
    if Path(name).name != name or not name.endswith(".json"):
        raise ValueError("Expected pending case filename")
    path = folder / name
    if path.resolve().parent != folder.resolve():
        raise ValueError("Invalid pending case")
    raw = path.read_bytes()
    case = json.loads(raw)
    store.refresh()
    row = next((r for r in store.rows if r["id"] == case["experience_id"] and r["approval"] == "approved" and active(r)), None)
    if not row:
        raise ValueError("Approved experience required")
    if not await approve(store, "local_promote_regression_case", dict(case=case, experience=row)):
        return False
    with (cases / name).open("xb") as out:
        out.write(raw)
    return True


def gate(store, rules):
    from resources.monitor import monitor
    monitor.wait()
    try:
        result = subprocess.run([sys.executable, "-B", "-m", "evals.run", "--gate"],
                                cwd=Path(__file__).resolve().parents[1], timeout=45,
                                input=json.dumps(dict(data=str(store.root.parent), project=store.project, rules=rules)),
                                capture_output=True, text=True,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode or result.stdout.strip() != "All regression cases passed":
            return result.stdout.strip() or "Regression runner failed"
    except (OSError, subprocess.SubprocessError):
        return "Regression runner unavailable or timed out"
    return ""


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=["propose", "promote"])
    parser.add_argument("target", help="Approved experience ID or pending filename")
    parser.add_argument("--case", type=Path, help="Local JSON test specification for proposal")
    args = parser.parse_args()
    store = ExperienceStore(settings.DATA_DIR, settings.BASE_DIR.name)
    if args.operation == "propose":
        if not args.case:
            parser.error("--case required")
        print(propose_regression_case(store, args.target, json.loads(args.case.read_bytes())))
    else:
        print("Promoted" if asyncio.run(promote(store, args.target)) else "Cancelled")
