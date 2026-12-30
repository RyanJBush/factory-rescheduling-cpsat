"""Candidate C: best admissible heuristic selection, hinting, strict-improvement acceptance, failures."""
import pytest

from frs import pipeline
from frs.model import Instance
from frs.pipeline import reschedule
from frs.repair import right_shift
from frs.solver import solve_reschedule

from handcrafted import CASES, inst, sched
from test_baselines import B1, B1_ORIG, B1_OUT

# Inadmissible-dispatch scenario (one machine): J1 due 100 [0,5), J2 due 1 [5,10); outage M1 [0, 1).
#   A: J1 [1,6), J2 [6,11)      D_A = 1 + 1 = 2 = D_max, T_A = 10
#   B: EDD puts J2 first: J2 [1,6), J1 [6,11)  D_B = 4 + 6 = 10 > 2 (inadmissible), T_B = 5
#   Under D <= 2 the only feasible order is J1 then J2 starting at 1/6 -> CP-SAT optimum T = 10 = T_A.
INADM = inst("inadm", ["M1"], [("J1", 100, [("J1.1", {"M1": 5})]), ("J2", 1, [("J2.1", {"M1": 5})])])
INADM_ORIG = sched(INADM, [("J1.1", "M1", 0), ("J2.1", "M1", 5)])
INADM_OUT = {"machine": "M1", "start": 0, "end": 1}


def _run(i, o, out, **kw):
    return reschedule(Instance.from_dict(i), o, out, **kw)


def _spy(objective=None, assignment=None, stability=None, status="OPTIMAL"):
    seen = {}

    def solver(ctx, d_max, *, hint=None, **kw):
        seen["hint"], seen["d_max"] = hint, d_max
        return {"status": status, "objective": objective, "best_bound": objective, "assignment": assignment,
                "solver_stability": stability, "solver_wall_time_s": 0.0, "params": {}}
    return solver, seen


def _resched(s):
    return {e["op"]: (e["machine"], e["start"]) for e in s["executions"] if e["status"] == "rescheduled"}


def test_admissible_dispatch_selected_as_fallback_and_hint():
    solver, seen = _spy(status="UNKNOWN")
    r = _run(B1, B1_ORIG, B1_OUT, solver=solver)
    a, b = r["baselines"]["A"], r["baselines"]["B"]
    assert (a["total_tardiness"], a["stability"], b["total_tardiness"], b["stability"]) == (5, 17, 0, 12)
    assert r["d_max"] == 17 and b["admissible"] and r["best_heuristic"] == "B"
    assert seen["d_max"] == 17 and seen["hint"] == _resched(b["schedule"])
    assert r["fallback_reason"] == "no_solution_unknown" and r["final"] == b["schedule"] and r["final_source"] == "B"
    assert r["engineering_failure"] is False


def test_zero_objective_heuristic_cannot_be_strictly_improved_by_real_solver():
    r = _run(B1, B1_ORIG, B1_OUT)
    assert r["solver"]["status"] == "OPTIMAL" and r["solver"]["objective"] == 0
    assert r["fallback_reason"] == "not_improved" and r["final_source"] == "B"
    assert r["final_validation"]["metrics"]["total_tardiness"] == 0


def test_equal_objective_candidate_falls_back():
    b_assign = {"J3.1": ("M2", 5), "J1.1": ("M1", 6), "J1.2": ("M2", 10)}
    solver, _ = _spy(objective=0, assignment=b_assign, stability=12)
    # The fake solver returns no tardiness variables, so it can only be judged by the legacy claim rule (M2C).
    r = _run(B1, B1_ORIG, B1_OUT, solver=solver, objective_claim="raw_objective")
    assert r["candidate_validation"]["valid"] and r["fallback_reason"] == "not_improved"
    assert r["final"] == r["baselines"]["B"]["schedule"] and not r["engineering_failure"]


def test_inadmissible_dispatch_rejected_but_reported():
    r = _run(INADM, INADM_ORIG, INADM_OUT)
    b = r["baselines"]["B"]
    assert b["valid"] and not b["admissible"] and (b["total_tardiness"], b["stability"]) == (5, 10)
    assert r["d_max"] == 2 and r["best_heuristic"] == "A"
    assert r["solver"]["status"] == "OPTIMAL" and r["solver"]["objective"] == 10
    assert r["fallback_reason"] == "not_improved" and r["final"] == r["repair"]
    assert r["final_validation"]["metrics"]["stability"] <= r["d_max"]


def test_strict_improvement_returns_candidate_c07():
    c = CASES["c07_frozen_healthy_inprogress_interrupt_reassign"]
    r = _run(c["instance"], c["original"], c["outage"], solver=solve_reschedule)
    best_T = r["baselines"][r["best_heuristic"]]["total_tardiness"]
    if r["fallback_used"]:
        assert r["final_validation"]["metrics"]["total_tardiness"] == best_T
    else:
        assert r["final_source"] == "cpsat" and r["final_validation"]["metrics"]["total_tardiness"] < best_T


def test_identical_heuristics_tie_prefers_a(monkeypatch):
    monkeypatch.setitem(pipeline.HEURISTICS, "B", right_shift)
    solver, _ = _spy(status="UNKNOWN")
    r = _run(B1, B1_ORIG, B1_OUT, solver=solver)
    assert r["baselines"]["B"]["admissible"] and r["best_heuristic"] == "A"


def test_invalid_dispatch_is_engineering_failure(monkeypatch):
    def broken(ctx):
        s = right_shift(ctx)
        e = next(x for x in s["executions"] if x["status"] == "rescheduled")
        e["start"], e["end"] = e["start"] - 100, e["end"] - 100
        return s
    monkeypatch.setitem(pipeline.HEURISTICS, "B", broken)
    r = _run(B1, B1_ORIG, B1_OUT)
    assert not r["baselines"]["B"]["valid"] and not r["baselines"]["B"]["admissible"]
    assert r["engineering_failure"] and r["engineering_failure_reason"] == "baseline_b_invalid"
    assert r["best_heuristic"] == "A" and r["final_admissible"]


def test_milestone1_mode_uses_repair_only():
    r = _run(B1, B1_ORIG, B1_OUT, heuristics=("A",))
    assert list(r["baselines"]) == ["A"] and r["best_heuristic"] == "A"
    assert r["final_validation"]["metrics"]["total_tardiness"] <= 5


def test_heuristics_must_start_with_a():
    with pytest.raises(ValueError):
        _run(B1, B1_ORIG, B1_OUT, heuristics=("B",))


@pytest.mark.parametrize("seed", range(20))
def test_property_final_never_worse_than_best_admissible_heuristic(seed):
    from randcase import random_case
    i, o, out = random_case(500 + seed, 5, 3, 3)
    r = _run(i, o, out, time_limit=2.0, seed=12345)
    adm = [b["total_tardiness"] for b in r["baselines"].values() if b["admissible"]]
    fT = r["final_validation"]["metrics"]["total_tardiness"]
    assert r["final_admissible"] and not r["engineering_failure"]
    assert fT <= min(adm) and r["baselines"]["A"]["admissible"]
    assert r["fallback_used"] is (r["final_source"] != "cpsat")
    if r["solver"]["status"] == "OPTIMAL":
        assert fT == r["solver"]["objective"]
