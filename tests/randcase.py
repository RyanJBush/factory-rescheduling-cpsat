"""Random feasible test scenarios (tests only; not a benchmark generator).

Builds a flexible job-shop instance, a feasible original schedule by randomized list scheduling with
random idle insertion (so that later rescheduling can move operations earlier), and a random outage on
a machine that is in use after the outage start.
"""
from __future__ import annotations

import random

from frs.model import Instance
from frs.outage import classify
from frs.validator import validate_original


def random_case(seed: int, n_jobs: int = 5, n_ops: int = 3, n_machines: int = 3, max_dur: int = 9):
    rng = random.Random(seed)
    machines = [f"M{i + 1}" for i in range(n_machines)]
    while True:
        jobs = []
        for j in range(n_jobs):
            ops = []
            for k in range(n_ops):
                elig = sorted(rng.sample(machines, rng.randint(1, min(3, n_machines))), key=machines.index)
                ops.append({"id": f"J{j + 1}.{k + 1}", "durations": {m: rng.randint(1, max_dur) for m in elig}})
            jobs.append({"id": f"J{j + 1}", "due": None, "ops": ops})
        free, end, rows = {m: 0 for m in machines}, {}, []
        nxt = {j: 0 for j in range(n_jobs)}
        while any(nxt[j] < n_ops for j in nxt):
            j = rng.choice([j for j in nxt if nxt[j] < n_ops])
            o = jobs[j]["ops"][nxt[j]]
            m = rng.choice(sorted(o["durations"], key=machines.index))
            s = max(free[m], end.get(j, 0)) + (rng.randint(1, 4) if rng.random() < 0.3 else 0)
            rows.append({"op": o["id"], "machine": m, "start": s, "end": s + o["durations"][m]})
            free[m] = end[j] = s + o["durations"][m]
            nxt[j] += 1
        for j, job in enumerate(jobs):
            job["due"] = max(1, end[j] - rng.randint(-6, 8))
        inst = {"name": f"rand{seed}", "machines": machines, "jobs": jobs, "meta": {"source": "tests.randcase"}}
        original = {"assignments": rows}
        assert validate_original(inst, original)["valid"]
        mk = max(r["end"] for r in rows)
        t_o = rng.randint(1, max(1, mk - 2))
        busy = sorted({r["machine"] for r in rows if r["end"] > t_o}, key=machines.index)
        if not busy:
            continue
        outage = {"machine": rng.choice(busy), "start": t_o, "end": t_o + rng.randint(1, max(2, mk // 3))}
        ctx = classify(Instance.from_dict(inst), original, outage)
        if ctx.U:
            return inst, original, outage
