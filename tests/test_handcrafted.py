"""Hand-derived expectations for every handcrafted scenario (outage semantics, repair, solver, fallback)."""
import pytest

from frs.model import Instance
from frs.outage import classify
from frs.pipeline import reschedule
from frs.repair import right_shift
from frs.solver import solve_original
from frs.validator import validate_original, validate_revised

from handcrafted import CASES, OUTAGE_CASES


@pytest.mark.parametrize("name", list(CASES))
def test_original_schedule_is_valid(name):
    c = CASES[name]
    assert validate_original(c["instance"], c["original"])["valid"]


def test_c01_no_outage_tardiness_and_original_optimiser():
    c = CASES["c01_no_outage_zero_tardiness"]
    rep = validate_original(c["instance"], c["original"])
    assert rep["metrics"]["total_tardiness"] == c["expected"]["original_tardiness"]
    out = solve_original(Instance.from_dict(c["instance"]), time_limit=2.0, seed=1)
    assert out["status"] == "OPTIMAL"
    v = validate_original(c["instance"], {"assignments": out["assignments"]})
    assert v["valid"], v["errors"]
    assert v["metrics"]["total_tardiness"] == c["expected"]["original_optimum_tardiness"]


@pytest.mark.parametrize("name", OUTAGE_CASES)
def test_classification_and_fragments(name):
    c = CASES[name]
    ctx = classify(Instance.from_dict(c["instance"]), c["original"], c["outage"])
    assert ctx.status == c["expected"]["classification"]
    assert ctx.fragments == c["expected"]["fragments"]


@pytest.mark.parametrize("name", OUTAGE_CASES)
def test_repair_matches_hand_derivation_and_validates(name):
    c = CASES[name]
    ctx = classify(Instance.from_dict(c["instance"]), c["original"], c["outage"])
    rep = right_shift(ctx)
    got = {e["op"]: (e["machine"], e["start"]) for e in rep["executions"] if e["status"] == "rescheduled"}
    assert got == c["expected"]["repair"]
    v = validate_revised(c["instance"], c["original"], c["outage"], rep)
    assert v["valid"], v["errors"]
    assert v["metrics"]["total_tardiness"] == c["expected"]["repair_tardiness"]
    assert v["metrics"]["stability"] == c["expected"]["d_max"]


@pytest.mark.parametrize("name", OUTAGE_CASES)
def test_pipeline_solver_optimum_and_fallback(name):
    """Hand-derived expectations are relative to the repair, i.e. Milestone 1 mode (Baseline A only)."""
    c = CASES[name]
    r = reschedule(Instance.from_dict(c["instance"]), c["original"], c["outage"], time_limit=2.0, seed=7,
                   heuristics=("A",))
    exp = c["expected"]
    assert r["d_max"] == exp["d_max"]
    assert r["solver"]["status"] == "OPTIMAL"
    assert r["solver"]["objective"] == exp["optimal_tardiness"]
    assert r["solver"]["best_bound"] == exp["optimal_tardiness"]
    assert not r["suspected_model_error"]
    assert r["fallback_used"] is exp["fallback"]
    if exp["fallback"]:
        assert r["fallback_reason"] == "not_improved"
        assert r["final"] == r["fallback_schedule"] == r["baselines"][r["best_heuristic"]]["schedule"]
        assert r["final_validation"]["metrics"]["total_tardiness"] == min(
            b["total_tardiness"] for b in r["baselines"].values() if b["admissible"])
    fv = r["final_validation"]
    assert fv["valid"], fv["errors"]
    assert fv["metrics"]["total_tardiness"] == exp["optimal_tardiness"]
    assert fv["metrics"]["stability"] <= exp["d_max"]
    if "final" in exp:
        got = {e["op"]: (e["machine"], e["start"]) for e in r["final"]["executions"] if e["status"] == "rescheduled"}
        assert got == exp["final"]
    # completed and frozen executions must be byte-identical to the original assignments
    orig = {a["op"]: a for a in c["original"]["assignments"]}
    for e in r["final"]["executions"]:
        if e["status"] in ("completed", "frozen"):
            assert (e["machine"], e["start"], e["end"]) == (orig[e["op"]]["machine"], orig[e["op"]]["start"], orig[e["op"]]["end"])


def test_frozen_operation_untouched_c07():
    c = CASES["c07_frozen_healthy_inprogress_interrupt_reassign"]
    r = reschedule(Instance.from_dict(c["instance"]), c["original"], c["outage"])
    a1 = next(e for e in r["final"]["executions"] if e["op"] == "A1")
    assert (a1["machine"], a1["start"], a1["end"], a1["status"]) == ("M2", 0, 6, "frozen")


def test_restart_exactly_at_recovery_is_accepted_c06():
    c = CASES["c06_start_exactly_at_recovery"]
    r = reschedule(Instance.from_dict(c["instance"]), c["original"], c["outage"])
    b1 = next(e for e in r["final"]["executions"] if e["op"] == "B1")
    assert b1["start"] == c["outage"]["end"]


@pytest.mark.parametrize("name", OUTAGE_CASES)
def test_pipeline_m2_mode_final_is_optimal_and_fallback_iff_heuristic_optimal(name):
    """Milestone 2 mode (A and B): the final schedule still attains the hand-derived budgeted optimum, and the
    fallback is used exactly when the best admissible heuristic already attains it."""
    c = CASES[name]
    exp = c["expected"]
    r = reschedule(Instance.from_dict(c["instance"]), c["original"], c["outage"], time_limit=2.0, seed=7)
    assert r["d_max"] == exp["d_max"] and r["solver"]["status"] == "OPTIMAL"
    assert r["solver"]["objective"] == exp["optimal_tardiness"]
    best_T = r["baselines"][r["best_heuristic"]]["total_tardiness"]
    assert r["fallback_used"] is (best_T <= exp["optimal_tardiness"])
    assert r["final_validation"]["metrics"]["total_tardiness"] == exp["optimal_tardiness"]
    assert r["final_validation"]["metrics"]["stability"] <= exp["d_max"] and r["final_admissible"]
    assert not r["engineering_failure"]
