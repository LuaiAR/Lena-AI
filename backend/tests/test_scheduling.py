import asyncio
from itertools import permutations, product
from pathlib import Path
from random import Random
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent import orchestrator, scheduling as s
from memory.short_term import ShortTermMemory
from skills.tasks_skill import TasksSkill
from tasks.store import TaskStore


def brute_finish(jobs, workers):
    # Independent reference: enumerate topological priority lists, assign
    # each job to its earliest free worker after all prerequisites.
    best = float("inf")
    for order in permutations(jobs):
        ends = {}
        free = [0]*workers
        for key in order:
            duration, deps = jobs[key]
            if not set(deps) <= ends.keys():
                break
            worker = free.index(min(free))
            start = max([free[worker]]+[ends[d] for d in deps])
            free[worker] = ends[key] = start+duration
        else:
            best = min(best, max(ends.values()))
    return best


class SolverTests(unittest.TestCase):
    def test_generated_schedules(self):
        rng = Random(51)
        for _ in range(50):
            jobs = {k:(rng.randint(1,8),[d for d in range(k) if rng.random()<.3]) for k in range(5)}
            workers = rng.randint(1,3)
            end, starts = s.earliest(jobs,workers)
            self.assertEqual(end,brute_finish(jobs,workers))
            times = {k:t for t,k in starts}
            self.assertEqual(set(times),set(jobs))
            for k,(_,deps) in jobs.items():
                self.assertTrue(all(times[d]+jobs[d][0]<=times[k] for d in deps))
            for t in range(end):
                self.assertLessEqual(sum(times[k]<=t<times[k]+jobs[k][0] for k in times),workers)

    def test_generated_budgets_and_deadlines(self):
        rng = Random(84)
        for _ in range(50):
            jobs = {k:(rng.randint(1,6),rng.randint(1,20)) for k in range(5)}
            limit = rng.randint(1,15)
            cost, score, keys = s.budget(jobs,limit)
            self.assertLessEqual(cost,limit)
            self.assertEqual(score,sum(jobs[k][1] for k in keys))
            options = [[i for i,used in enumerate(bits) if used] for bits in product([0,1],repeat=5)]
            self.assertEqual(score,max(sum(jobs[i][1] for i in opt) for opt in options
                                       if sum(jobs[i][0] for i in opt)<=limit))
            def fits(order):
                elapsed = 0
                for k in order:
                    elapsed += jobs[k][0]
                    if elapsed>jobs[k][1]:
                        return False
                return True
            order = s.deadlines(jobs)
            self.assertEqual(order is not None,any(fits(seq) for seq in permutations(jobs)))
            if order:
                self.assertTrue(fits(order))

    def test_formats(self):
        self.assertEqual(s.solve("2 workers: Tasks: Build=2; Test=3 after Build; Docs=4. Earliest finish?"),
                         "Earliest finish at 5. Start Build at 0, Docs at 0, Test at 2.")
        self.assertEqual(s.solve("Tasks: red blocked; blue pending; green pending depends on red. Which tasks are ready?"),"blue")
        self.assertEqual(s.solve("Maximize total value within 5 units. (units, value): A(4, 6), B(3, 5), C(2, 3)."),
                         "B, C. Total value 8 using 5 units.")
        self.assertEqual(s.solve("1 worker: Jobs: A duration 4 due 5, B duration 2 due 2. Order to meet all deadlines?"),
                         "No order meets every deadline.")

    def test_invalid_or_unsupported(self):
        for prompt in ("two workers: Jobs A=3 after X. Earliest finish?",
                       "2 workers: Jobs A=3 after B, B=1 after A. Earliest finish?",
                       "2 workers: Jobs A=3, A=2. Earliest finish?",
                       "2 workers: Jobs A=3. Earliest finish? Also save it.",
                       "Run an installer", "Tasks A pending. Delete everything"):
            self.assertIsNone(s.solve(prompt))
        with self.assertRaises(ValueError):
            s.earliest({k:(1,[]) for k in range(10)},2)


class PlanTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db=TaskStore(Path(self.enterContext(tempfile.TemporaryDirectory())))

    def add(self,title,**kw):
        return self.db.create(title,**kw)[0]["id"]

    def test_nested_preview(self):
        root=self.add("Release")
        sub=self.add("Prepare",parent_id=root)
        a=self.add("Compile",parent_id=sub)
        b=self.add("Check",parent_id=sub,depends_on=[a])
        original=self.db.path.read_bytes()
        self.assertEqual([r["id"] for r in self.db.preview()],[a,b,sub,root])
        self.assertEqual(self.db.select(ready=True)[0]["id"],a)
        self.assertEqual(self.db.path.read_bytes(),original)
        self.db.update(root,"blocked")
        self.assertFalse(self.db.preview())
        with self.assertRaises(ValueError):
            self.db.update(a,"in_progress")
        self.db.update(root,"pending")
        self.db.update(sub,blockers=["pending input"])
        self.assertFalse(self.db.preview())

    def test_mixed_cycles(self):
        root=self.add("Work")
        a=self.add("Part",parent_id=root)
        helper=self.add("External",depends_on=[root])
        for key,dep in [(a,root),(a,helper),(root,a)]:
            with self.assertRaisesRegex(ValueError,"cycle"):
                self.db.update(key,depends_on=[dep])
        self.assertEqual(self.db.select(ready=True)[0]["id"],a)

    async def test_inherited_gate_and_filter(self):
        gate=self.add("Gate",project="A")
        root=self.add("Package",depends_on=[gate],project="B")
        child=self.add("Compress",parent_id=root)
        self.assertFalse(self.db.preview("B"))
        self.db.complete(gate,"ready")
        data=(await TasksSkill(self.db).execute("next_task",{"project":"B"})).data
        self.assertEqual(data["id"],child)
        self.assertEqual(data["if_prior_steps_succeed"][0]["id"],root)
        self.db.complete(child,"compressed")
        self.db.complete(root,"checked")
        with self.assertRaises(ValueError):
            self.add("Late",parent_id=root)

    async def test_no_side_effects(self):
        bot=orchestrator.Orchestrator.__new__(orchestrator.Orchestrator)
        bot._turn_lock=asyncio.Lock()
        bot.short_memory=ShortTermMemory()
        bot._broadcast_evidence=AsyncMock()
        bot._build_messages=AsyncMock(side_effect=lambda q, turn:([{"role":"system","content":"sys"},
                                                       {"role":"user","content":q}],[]))
        bot._chat_call=AsyncMock(return_value={"message":{"tool_calls":[{"function":{"name":"create_task"}}]}})
        with patch.object(orchestrator,"skill_registry") as registry:
            registry.get_all_tools.return_value=[]
            self.assertEqual(await bot.process("Tasks A done, B pending depends on A. Which tasks are ready?"),"B")
            bot._chat_call.assert_not_called()
            self.assertIn("No tool",await bot.process("Create a project, plan only"))
            self.assertEqual(bot._chat_call.call_args.args[1],[])
            bot._chat_call.return_value={"message":{"content":"<tool_call>{}</tool_call>"}}
            self.assertIn("No tool",await bot.process("Dry run: create a folder"))
            registry.execute_tool.assert_not_called()
