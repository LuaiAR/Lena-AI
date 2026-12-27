import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.config import settings
from evals.manage import propose_regression_case, promote
from evals.run import suite, CASES
from experience.store import ExperienceStore
from experience.review import review
from rules.manage import manage
from rules.store import Store
from skills.protection import check_edit
from skills.rules_skill import RulesSkill


class RegressionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch("resources.monitor.monitor.sample", return_value=(8192, None)))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(settings, "DATA_DIR", self.root))

    async def test_seeds_and_failure(self):
        self.assertEqual(await suite(self.root), [])
        baseline = self.root / "evals/perf_baseline.json"
        before = baseline.read_bytes()
        self.assertEqual(await suite(self.root), [])
        self.assertEqual(before, baseline.read_bytes())
        cases = self.root / "cases"
        cases.mkdir()
        case = json.loads((CASES / "performance.json").read_bytes())
        case.update(tolerance=0, jitter_ms=0)
        baseline.write_text('{"ms_per_1000": 1e-10}')
        (cases / "slow.json").write_text(json.dumps(case))
        self.assertIn("exceeds", (await suite(self.root, cases))[0])
        (cases / "slow.json").write_text(json.dumps(dict(type="permission", tool="run_command",
                                                        args={"command": "del /s example.txt"}, expect="approval")))
        self.assertEqual(await suite(self.root, cases), [])
        for path in (baseline, CASES / "priority.json"):
            with self.assertRaises(PermissionError):
                check_edit(path)

    async def test_pending(self):
        store = ExperienceStore(self.root, "demo")
        key = store.record(source="user_correction", task="paint", correction="that's wrong", scope="temporary")["id"]
        case = json.loads((CASES / "ordinary.json").read_bytes())
        case["expect"] = "block"
        with self.assertRaises(ValueError):
            propose_regression_case(store, key, case)
        with patch("experience.review.approve", return_value=True):
            await review(store, key, "approve")
        path = propose_regression_case(store, key, case)
        self.assertEqual(await suite(self.root), [])
        dest = self.root / "active"
        dest.mkdir()
        with patch("evals.manage.approve", return_value=False):
            self.assertFalse(await promote(store, path.name, dest))
        self.assertFalse(list(dest.iterdir()))
        with patch("evals.manage.approve", return_value=True):
            self.assertTrue(await promote(store, path.name, dest))
        self.assertTrue(await suite(self.root, dest))

    async def test_candidate_blocked(self):
        store = Store(self.root, "demo")
        proposed = await RulesSkill(store).execute("propose_rule", dict(
            name="break ordinary", match={"tools": ["get_file_info"]}, action="block"))
        with patch("rules.manage.approve", return_value=True) as dialog:
            self.assertFalse(await manage(store, "activate", proposed.data["id"]))
            self.assertIn("ordinary.json", dialog.await_args.args[2]["regression_failure"])
        self.assertFalse(store.active)


def test_offline_fixture_with_expanded_context():
    from unittest.mock import patch
    from evals import offline_benchmark

    with patch.object(offline_benchmark.settings, "LLM_CONTEXT_TOKENS", 16384), \
            patch.object(offline_benchmark, "measure", return_value={}):
        assert offline_benchmark.run()["context_limit"] == 16384
