"""Read-only, bounded scheduling calculations for explicit job lists."""
from functools import lru_cache
from graphlib import CycleError, TopologicalSorter
from itertools import combinations
import re

_ID = r"[A-Za-z][A-Za-z0-9_]{0,23}"
_NUM = r"[0-9]{1,5}"
_WORKERS = {"one":1,"two":2,"three":3,"four":4}


def prerequisites(jobs):
    """Reject unknown jobs and cycles before attempting a schedule."""
    if any(d not in jobs for _, deps in jobs.values() for d in deps):
        raise ValueError("Unknown prerequisite")
    try:
        TopologicalSorter({k: deps for k, (_, deps) in jobs.items()}).prepare()
    except CycleError:
        raise ValueError("Circular prerequisites") from None


def earliest(jobs, workers):
    """Exact nonpreemptive schedule, identical workers, release time zero."""
    if not 1 <= len(jobs) <= 9 or not 1 <= workers <= 4:
        raise ValueError("Schedule too large")
    prerequisites(jobs)
    if any(duration <= 0 for duration, _ in jobs.values()):
        raise ValueError("Durations must be positive")
    workers = min(len(jobs), workers)

    @lru_cache(maxsize=12000)
    def visit(done, running):
        if len(done) == len(jobs):
            return 0, ()
        if visit.cache_info().misses > 12000:
            raise ValueError("Schedule search limit reached")
        active = dict(running)
        ready = sorted(k for k, (_, deps) in jobs.items()
                       if k not in done and k not in active and set(deps) <= done)
        capacity = min(workers-len(active), len(ready))
        best = None
        # Leaving a worker free can be optimal when a prerequisite finishes soon.
        for count in range(capacity, -1, -1):
            if not count and not running:
                continue
            for chosen in combinations(ready, count):
                work = running + tuple((k, jobs[k][0]) for k in chosen)
                elapsed = min(t for _, t in work)
                finished = frozenset(k for k, t in work if t == elapsed)
                remaining = tuple(sorted((k, t-elapsed) for k, t in work if t > elapsed))
                tail, starts = visit(done | finished, remaining)
                if best is None or elapsed+tail < best[0]:
                    best = elapsed+tail, tuple((0,k) for k in chosen) + tuple(
                        (t+elapsed,k) for t,k in starts)
        if best is None:
            raise ValueError("No feasible schedule")
        return best
    return visit(frozenset(), ())


def deadlines(jobs):
    """Earliest due date minimizes maximum lateness for one worker."""
    order = sorted(jobs, key=lambda k: jobs[k][1])
    elapsed = 0
    for k in order:
        duration, due = jobs[k]
        elapsed += duration
        if elapsed > due:
            return None
    return order


def budget(jobs, limit):
    """0/1 knapsack. Prefer lower cost on equal value."""
    if len(jobs)>50 or limit>2000:
        raise ValueError("Budget search limit reached")
    states = {0:(0,())}
    for k,(cost,value) in sorted(jobs.items()):
        for spent,(score,names) in list(states.items()):
            total = spent+cost
            if total<=limit and score+value>states.get(total,(-1,()))[0]:
                states[total] = score+value, names+(k,)
    cost = max(states, key=lambda n:(states[n][0],-n))
    return cost, *states[cost]


def _parse_rows(body, pattern):
    jobs = {}
    for item in re.split(r"(?:[,;](?!\s*\d+\s*\))|\n)\s*",body.strip()):
        m = re.fullmatch(pattern,item.strip(),re.I)
        if not m or m[1] in jobs:
            raise ValueError("Unrecognized or duplicate job")
        jobs[m[1]] = m.groups()[1:]
    return jobs


def _deps(raw):
    return tuple(re.split(r"\s+(?:and|&)\s+",raw,flags=re.I)) if raw else ()


def _names(keys, short):
    return ("".join(keys) if short and all(len(k)==1 for k in keys)
            else ", ".join(keys)) or "None"


def solve(text):
    """Full matches only. Do not infer omitted constraints or act on a task."""
    if len(text)>1600:
        return None
    try:
        return _solve(text.strip())
    except ValueError:
        return None


def _solve(text):
    m = re.fullmatch(r"(one|two|three|four|[1-4]) workers?[.:]\s*(?:jobs|tasks)\s*:?\s*"
                     r"([^.?]+)[.?]\s*(?:what is the )?earliest (?:finish|completion)"
                     r"(?: time| minute)?(?: starting at 0)?[?.]?\s*(integer only|number only)?[.]?",text,re.I)
    if m:
        workers = _WORKERS.get(m[1].lower()) or int(m[1])
        jobs = _parse_rows(m[2],rf"({_ID})\s*=\s*({_NUM})(?: minutes?)?"
                             rf"(?: after (?:both )?({_ID}(?: (?:and|&) {_ID})*))?")
        duration, starts = earliest({k:(int(d),_deps(deps)) for k,(d,deps) in jobs.items()}, workers)
        if m[3]:
            return str(duration)
        schedule = ", ".join(f"{k} at {t}" for t,k in starts)
        return f"Earliest finish at {duration}. Start {schedule}."

    m = re.fullmatch(r"(?:one|1) worker(?:, no preemption)?[.:]\s*(?:jobs|tasks)\s*:?\s*"
                     r"([^.?]+)\.\s*(?:start at 0\.\s*)?(?:what )?order (?:to meet|meets) all deadlines"
                     r"[?.]?\s*((?:[a-z]+ )?letters only)?[.]?",text,re.I)
    if m:
        jobs = _parse_rows(m[1],rf"({_ID}) duration ({_NUM}) due (?:minute )?({_NUM})")
        order = deadlines({k:(int(d),int(due)) for k,(d,due) in jobs.items()})
        if order is None:
            return "No order meets every deadline."
        return _names(order,m[2])

    m = re.fullmatch(r"(?:choose|maximize) (?:highest )?total value within ([0-9]{1,4}) (hours|minutes|units)"
                     r"\.\s*(?:each job at most once, )?\(\2,\s*value\):\s*([^.?]+)"
                     r"[.?]?\s*((?:reply with |return )?(?:selected )?letters(?: sorted)?[,]? (?:no spaces|only))?[.]?",text,re.I)
    if m:
        jobs = _parse_rows(m[3],rf"({_ID})\s*\(\s*({_NUM})\s*,\s*({_NUM})\s*\)")
        cost, value, keys = budget({k:(int(d),int(v)) for k,(d,v) in jobs.items()},int(m[1]))
        if m[4]:
            return _names(keys,True)
        return f"{_names(keys,False)}. Total value {value} using {cost} {m[2]}."

    m = re.fullmatch(r"tasks\s*:?\s+([^.?]+)\.\s*(?:(?:return|list|show) (?:all )?(?:currently )?"
                     r"(?:actionable|ready) (?:tasks|task letters)(?: sorted)?(?: with no spaces)?|"
                     r"which tasks are (?:ready|actionable))[.?]?",text,re.I)
    if m:
        rows = _parse_rows(m[1],rf"({_ID}) (pending|blocked|done|cancelled|in_progress)"
                           rf"(?: independent| depends on ({_ID}(?: (?:and|&) {_ID})*))?")
        jobs = {k:(status.lower(),_deps(deps)) for k,(status,deps) in rows.items()}
        prerequisites(jobs)
        ready = sorted(k for k,(status,deps) in jobs.items() if status=="pending" and
                       all(jobs[d][0]=="done" for d in deps))
        return _names(ready,"no spaces" in text.lower())
    return None
