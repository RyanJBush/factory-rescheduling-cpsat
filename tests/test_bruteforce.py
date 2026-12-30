"""Independent exhaustive optimum vs CP-SAT, including the budget-binding case and a horizon-sensitivity check."""
import random

import pytest

from frs.bruteforce import brute_force
from frs.model import Instance
from frs.outage import classify
from frs.pipeline import reschedule
from frs.solver import horizon, solve_reschedule
from frs.validator import validate_original

from handcrafted import CASES, OUTAGE_CASES, inst

SMALL = [n for n in OUTAGE_CASES if len(classify(Instance.from_dict(CASES[n]["instance"]), CASES[n]["original"], CASES[n]["outage"]).U) <= 3]


@pytest.mark.parametrize("name", SMALL)
def test_bruteforce_agrees_with_cpsat_under_budget(name):
    c = CASES[name]
    I = Instance.from_dict(c["instance"])
    ctx = classify(I, c["original"], c["outage"])
    H = horizon(ctx)
    d_max = c["expected"]["d_max"]
    bf = brute_force(c["instance"], c["original"], c["outage"], d_max, H)
    bf_wide = brute_force(c["instance"], c["original"], c["outage"], d_max, H + 15)  # horizon sensitivity
    sol = solve_reschedule(ctx, d_max, time_limit=2.0, seed=3)
    assert sol["status"] == "OPTIMAL"
    assert bf["tardiness"] == bf_wide["tardiness"] == sol["objective"] == c["expected"]["optimal_tardiness"]


def test_budget_is_binding_c08():
    c = CASES["c08_binding_stability_budget"]
    I = Instance.from_dict(c["instance"])
    ctx = classify(I, c["original"], c["outage"])
    H = horizon(ctx)
    exp = c["expected"]
    bf_con = brute_force(c["instance"], c["original"], c["outage"], exp["d_max"], H)
    bf_unc = brute_force(c["instance"], c["original"], c["outage"], None, H)
    cp_con = solve_reschedule(ctx, exp["d_max"], time_limit=2.0, seed=3)
    cp_unc = solve_reschedule(ctx, None, time_limit=2.0, seed=3)
    assert bf_con["tardiness"] == cp_con["objective"] == exp["optimal_tardiness"] == 7
    assert bf_unc["tardiness"] == cp_unc["objective"] == exp["unconstrained_optimal_tardiness"] == 5
    assert cp_unc["solver_stability"] > exp["d_max"]  # the unconstrained optimum violates the budget
    assert cp_con["solver_stability"] <= exp["d_max"]
    assert bf_con["assignment"] == exp["final"]


def _random_tiny(seed):
    """2 machines, 2 jobs x 2 ops, outage on M1; at most 3 reschedulable ops (else resampled)."""
    rng = random.Random(seed)
    while True:
        jobs = []
        for j in range(2):
            ops = []
            for k in range(2):
                ms = rng.choice([["M1"], ["M2"], ["M1", "M2"]])
                ops.append((f"J{j}O{k}", {m: rng.randint(1, 4) for m in ms}))
            jobs.append((f"J{j}", rng.randint(3, 9), ops))
        i = inst(f"rand{seed}", ["M1", "M2"], jobs)
        I = Instance.from_dict(i)
        # simple feasible original schedule: list scheduling in job-interleaved order on first eligible machine
        free, rows, end = {"M1": 0, "M2": 0}, [], {}
        order = [(j, k) for k in range(2) for j in range(2)]
        for j, k in order:
            o = I.jobs[j].ops[k]
            m = min(o.durations, key=lambda mm: max(free[mm], end.get((j, k - 1), 0)) + o.durations[mm])
            s = max(free[m], end.get((j, k - 1), 0))
            rows.append({"op": o.id, "machine": m, "start": s, "end": s + o.durations[m]})
            free[m] = end[(j, k)] = s + o.durations[m]
        original = {"assignments": rows}
        assert validate_original(i, original)["valid"]
        mk = max(r["end"] for r in rows)
        t_o = rng.randint(1, max(1, mk - 1))
        outage = {"machine": "M1", "start": t_o, "end": t_o + rng.randint(1, 4)}
        ctx = classify(I, original, outage)
        if 1 <= len(ctx.U) <= 3:
            return i, original, outage


@pytest.mark.parametrize("seed", range(10))
def test_random_tiny_bruteforce_vs_pipeline(seed):
    i, original, outage = _random_tiny(seed)
    I = Instance.from_dict(i)
    r = reschedule(I, original, outage, time_limit=2.0, seed=11)
    ctx = classify(I, original, outage)
    bf = brute_force(i, original, outage, r["d_max"], horizon(ctx))
    assert r["solver"]["status"] == "OPTIMAL"
    assert r["solver"]["objective"] == bf["tardiness"]
    assert r["final_validation"]["valid"]
    assert r["final_validation"]["metrics"]["total_tardiness"] == bf["tardiness"]
