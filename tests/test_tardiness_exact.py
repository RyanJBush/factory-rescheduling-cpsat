"""Milestone 2C: exact tardiness, objective accounting, retrospective replay and the prepared corrected run.

"Exact" is a property of the returned variables. CP-SAT's reported objective_value can still be stale (too high) when a
solve stops early; that second cause has its own tests, for the strict default and for the proposed claim rule.

The model-level tests fix a schedule and MAXIMISE total tardiness. The exact model then has one possible value; the
legacy lower bound has slack. They are proven optima of tiny models, so they do not depend on a time limit.
Instances are hand-made or from tests.randcase. dev_14, dev_16 and stress_17 are only read from saved evidence.
"""
import importlib.util
import json
from pathlib import Path

import pytest
from ortools.sat.python import cp_model

from frs import accounting, pipeline
from frs.accounting import (discrepancy_cause, discrepancy_class, expected_job_tardiness, job_tardiness_check, original_accounting,
                            reschedule_accounting, retrospective_decision)
from frs.generator import generate_instance, make_scenario
from frs.model import Instance
from frs.outage import assemble, classify
from frs.pipeline import reschedule
from frs.repair import right_shift
from frs.solver import (add_tardiness, build_original_model, build_reschedule_model, original_objective_weight,
                        solve_original, solve_reschedule)
from frs.validator import validate_original, validate_revised

from handcrafted import CASES, inst, sched
from randcase import random_case
from test_candidate_selection import INADM, INADM_ORIG, INADM_OUT

ROOT = Path(__file__).resolve().parents[1]
FORMS = ("exact", "legacy_lower_bound")
C07 = CASES["c07_frozen_healthy_inprogress_interrupt_reassign"]


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


rp, cmp_, run = _load("replay_decisions"), _load("compare_m2c"), _load("run_m2c_eval")


def _maximise(model, tard):
    """Largest total tardiness the model allows: (status, total, per-job values)."""
    model.clear_objective()
    model.maximize(sum(tard))
    sv = cp_model.CpSolver()
    sv.parameters.num_workers = 1
    sv.parameters.max_time_in_seconds = 20
    st = sv.solve(model)
    return sv.status_name(st), [sv.value(t) for t in tard] if st in (cp_model.OPTIMAL, cp_model.FEASIBLE) else None


def _fix(b, rows):
    for op, (m, st) in rows.items():
        b["model"].add(b["s"][op] == st)
        b["model"].add(b["x"][(op, m)] == 1)


def _true(instance, end):
    return [max(0, end[j["ops"][-1]["id"]] - j["due"]) for j in instance["jobs"]]


# --- one tardiness variable -------------------------------------------------------------------------------------
@pytest.mark.parametrize("completion,due,expected", [(5, 9, 0), (9, 9, 0), (12, 9, 3), (0, 9, 0), (30, 1, 29), (5, 100, 0)])
@pytest.mark.parametrize("fixed", [False, True], ids=["variable_completion", "constant_completion"])
def test_exact_tardiness_has_exactly_one_value(completion, due, expected, fixed):
    for sense in ("minimize", "maximize"):
        m = cp_model.CpModel()
        c = completion if fixed else m.new_int_var(0, 30, "c")
        if not fixed:
            m.add(c == completion)
        t = add_tardiness(m, "T", c, due, 30)
        getattr(m, sense)(t)
        sv = cp_model.CpSolver()
        assert sv.solve(m) == cp_model.OPTIMAL and sv.value(t) == expected


def test_legacy_lower_bound_allows_slack_negative_control():
    m = cp_model.CpModel()
    t = add_tardiness(m, "T", 12, 9, 30, "legacy_lower_bound")
    assert _maximise(m, [t]) == ("OPTIMAL", [30])


def test_unknown_formulation_is_rejected():
    with pytest.raises(ValueError, match="unknown tardiness formulation"):
        add_tardiness(cp_model.CpModel(), "T", 1, 1, 5, "typo")


# --- whole models with a fixed schedule --------------------------------------------------------------------------
# Three jobs on one machine: early (E: ends 2, due 5), on time (O: ends 5, due 5), late (L: ends 9, due 6 -> 3).
THREE = inst("three", ["M1"], [("E", 5, [("E.1", {"M1": 2})]), ("O", 5, [("O.1", {"M1": 3})]), ("L", 6, [("L.1", {"M1": 4})])])
THREE_ROWS = {"E.1": ("M1", 0), "O.1": ("M1", 2), "L.1": ("M1", 5)}


@pytest.mark.parametrize("form", FORMS)
def test_original_model_early_on_time_and_late_jobs(form):
    b = build_original_model(Instance.from_dict(THREE), tardiness=form)
    _fix(b, THREE_ROWS)
    status, values = _maximise(b["model"], b["tard"])
    assert status == "OPTIMAL"
    assert values == [0, 0, 3] if form == "exact" else sum(values) > 3


@pytest.mark.parametrize("seed", range(6000, 6012))
def test_reschedule_model_has_no_slack_for_a_fixed_schedule(seed):
    """Right-shift repair as the fixed schedule, with and without the budget: exact max = true tardiness."""
    i, o, out = random_case(seed, n_jobs=5, n_ops=3, n_machines=3)
    ctx = classify(Instance.from_dict(i), o, out)
    a = right_shift(ctx)
    v = validate_revised(i, o, out, a)
    true = _true(i, {e["op"]: e["end"] for e in a["executions"]})
    assert v["valid"] and sum(true) == v["metrics"]["total_tardiness"]
    rows = {e["op"]: (e["machine"], e["start"]) for e in a["executions"] if e["status"] == "rescheduled"}
    for budget in (v["metrics"]["stability"], None):
        got = {}
        for form in FORMS:
            b = build_reschedule_model(ctx, budget, tardiness=form)
            _fix(b, rows)
            status, got[form] = _maximise(b["model"], b["tard"])
            assert status == "OPTIMAL"
        assert got["exact"] == true
        assert sum(got["legacy_lower_bound"]) > sum(true)


def test_frozen_completed_and_interrupted_jobs_are_exact():
    """Completed (C), frozen (F) and interrupted (I) jobs; C and F have constant completion times."""
    i = inst("classes", ["M1", "M2", "M3"], [("C", 1, [("C.1", {"M1": 3})]), ("F", 4, [("F.1", {"M2": 8})]),
                                             ("I", 9, [("I.1", {"M3": 6})]), ("U", 50, [("U.1", {"M1": 2})])])
    o = sched(i, [("C.1", "M1", 0), ("F.1", "M2", 0), ("I.1", "M3", 0), ("U.1", "M1", 6)])
    out = {"machine": "M3", "start": 4, "end": 7}
    ctx = classify(Instance.from_dict(i), o, out)
    b = build_reschedule_model(ctx, None)
    assert set(b["s"]) == {"I.1", "U.1"}
    _fix(b, {"I.1": ("M3", 7), "U.1": ("M1", 6)})
    assert _maximise(b["model"], b["tard"]) == ("OPTIMAL", [2, 4, 4, 0])  # 3-1, 8-4, 13-9, early
    sol = solve_reschedule(ctx, None, time_limit=5.0)
    assert sol["status"] == "OPTIMAL" and sol["objective"] == 10 and sol["solver_job_tardiness"] == {"C": 2, "F": 4, "I": 4, "U": 0}


# --- same optimum, bounds, Correction E --------------------------------------------------------------------------
@pytest.mark.parametrize("seed", range(6100, 6108))
def test_both_formulations_have_the_same_optimum_and_a_valid_bound(seed):
    i, o, out = random_case(seed, n_jobs=4, n_ops=2, n_machines=3, max_dur=6)
    ctx = classify(Instance.from_dict(i), o, out)
    d_max = validate_revised(i, o, out, right_shift(ctx))["metrics"]["stability"]
    for budget in (d_max, None):
        s = {f: solve_reschedule(ctx, budget, time_limit=10.0, tardiness=f) for f in FORMS}
        assert {x["status"] for x in s.values()} == {"OPTIMAL"}
        assert s["exact"]["objective"] == s["legacy_lower_bound"]["objective"]
        v = validate_revised(i, o, out, assemble(ctx, s["exact"]["assignment"]), d_max=budget)
        a = reschedule_accounting(s["exact"], v["metrics"]["total_tardiness"], schedule_feasible=v["valid"])
        assert a["consistent"] and a["solver_best_bound"] == a["raw_solver_objective"] == a["recomputed_total_tardiness"]


@pytest.mark.parametrize("form", FORMS)
def test_correction_e_weight_is_unchanged(form):
    x = Instance.from_dict(THREE)
    out = solve_original(x, time_limit=5.0, seed=1, tardiness=form)
    assert out["tardiness_weight_K"] == original_objective_weight(x)["K"] == 3 * 9 + 1
    a = original_accounting(THREE, {"assignments": out["assignments"]}, out, out["tardiness_weight_K"])
    assert out["status"] == "OPTIMAL" and a["consistent"] and a["implied_tardiness_slack"] == 0


# --- early-stopped incumbents ------------------------------------------------------------------------------------
def test_early_stopped_incumbents_have_exact_tardiness_variables():
    """Stop after the first solution: FEASIBLE incumbents by construction, no dependence on machine speed."""
    feasible = 0
    for seed in range(6200, 6212):
        i, o, out = random_case(seed, n_jobs=10, n_ops=3, n_machines=4, max_dur=12)
        for j in i["jobs"]:
            j["due"] = max(1, j["due"] // 2)
        ctx = classify(Instance.from_dict(i), o, out)
        b = build_reschedule_model(ctx, None)
        sv = cp_model.CpSolver()
        sv.parameters.num_workers = 1
        sv.parameters.stop_after_first_solution = True
        st = sv.solve(b["model"])
        assert st in (cp_model.FEASIBLE, cp_model.OPTIMAL)
        feasible += st == cp_model.FEASIBLE
        asg = {op: (next(m for (oo, m), x in b["x"].items() if oo == op and sv.boolean_value(x)), sv.value(s)) for op, s in b["s"].items()}
        v = validate_revised(i, o, out, assemble(ctx, asg), claimed={"total_tardiness": sum(sv.value(t) for t in b["tard"])})
        assert v["valid"], v["errors"]
        assert round(sv.objective_value) >= v["metrics"]["total_tardiness"]
    assert feasible >= 6  # otherwise this test would say nothing about early-stopped incumbents


def test_reported_objective_can_be_stale_although_the_variables_are_exact():
    """Known CP-SAT 9.15 behaviour on a synthetic instance (non-benchmark seed), bounded by deterministic time. The
    generator accepts it because the schedule and the variables are exact, and the record keeps both numbers."""
    x, _ = generate_instance("large", "low", 8003, "syn8003")
    o = solve_original(x, time_limit=30.0, seed=12345, workers=1, deterministic_limit=0.5)
    a = original_accounting(x.to_dict(), {"assignments": o["assignments"]}, o, o["tardiness_weight_K"], schedule_feasible=True,
                            claim="returned_variables")
    assert a["exception_invoked"] and a["issues"] == [] and a["verified_objective"] == a["reconstructed_weighted_objective"]
    assert o["status"] == "FEASIBLE" and o["total_tardiness"] == a["actual_total_tardiness"]
    assert a["objective_at_returned_variables"] == a["reconstructed_weighted_objective"] < a["raw_weighted_objective"]
    assert a["discrepancy_cause"] == "reported_objective_stale" and a["consistent"] is False


# --- accounting --------------------------------------------------------------------------------------------------
def test_discrepancy_classes():
    assert [discrepancy_class(r, 10) for r in (10, 11, 9, None)] == ["exact", "over_reported", "under_reported", "not_applicable"]


@pytest.mark.parametrize("raw,at_vars,true,cause", [
    (10, 10, 10, None), (10, None, 10, None), (12, 12, 10, "returned_variables_above_schedule"), (12, 10, 10, "reported_objective_stale"),
    (13, 12, 10, "returned_variables_above_schedule"), (12, None, 10, "unexplained"), (9, 10, 10, "unexplained"),
    (12, 9, 10, "unexplained"), (10, 12, 10, "unexplained"), (None, None, None, None)])
def test_discrepancy_causes(raw, at_vars, true, cause):
    assert discrepancy_cause(raw, at_vars, true) == cause


def test_accounting_keeps_raw_values_and_flags_every_difference():
    def acc(raw, true, bound):
        return reschedule_accounting({"objective": raw, "best_bound": bound, "status": "FEASIBLE"}, true, schedule_feasible=True)
    over = acc(12, 10, 4)
    assert (over["raw_solver_objective"], over["recomputed_total_tardiness"], over["objective_discrepancy"]) == (12, 10, 2)
    assert over["consistent"] is False and acc(8, 10, 4)["consistent"] is False and acc(10, 10, 4)["consistent"] is True
    assert acc(10, 10, 11)["consistent"] is False and acc(10, 10, 11)["bound_not_above_recomputed"] is False
    assert reschedule_accounting({"status": "UNKNOWN"}, None, schedule_feasible=None)["consistent"] is None


def test_original_objective_is_reconstructed_and_slack_is_measured():
    o = {"assignments": [{"op": k, "machine": m, "start": s, "end": s + d} for (k, (m, s)), d in zip(THREE_ROWS.items(), (2, 3, 4))]}
    a = original_accounting(THREE, o, {"objective": 28 * 3 + 16, "status": "OPTIMAL"}, 28)
    assert a["consistent"] and (a["actual_total_tardiness"], a["actual_sum_of_operation_ends"]) == (3, 16)
    b = original_accounting(THREE, o, {"objective": 28 * 5 + 16, "status": "FEASIBLE"}, 28)
    assert b["discrepancy_class"] == "over_reported" and b["implied_tardiness_slack"] == 2 and not b["consistent"]
    assert original_accounting(THREE, o, {"objective": 28 * 2 + 16}, 28)["discrepancy_class"] == "under_reported"


# --- pipeline stays strict ----------------------------------------------------------------------------------------
def _altered(delta=0, bound=None, status=None, **over):
    """Real solve whose reported objective (rounded and unrounded), bound or status is then falsified."""
    def solver(ctx, d_max, **kw):
        s = solve_reschedule(ctx, d_max, **kw)
        s.update(objective=s["objective"] + delta, raw_objective_value=s["raw_objective_value"] + delta, status=status or s["status"])
        if bound is not None:
            s.update(best_bound=bound, raw_best_bound=float(bound))
        return {**s, **over}
    return solver


def _run_claim(solver, claim=None):
    """C07 with A only: h* = 5, optimum 3."""
    return reschedule(Instance.from_dict(C07["instance"]), C07["original"], C07["outage"], heuristics=("A",), solver=solver,
                      objective_claim=claim)


@pytest.mark.parametrize("delta,cls", [(1, "over_reported"), (-1, "under_reported")])
def test_legacy_raw_objective_rule_rejects_any_difference(delta, cls):
    """The rule of the original M2 run, still available explicitly."""
    r = _run_claim(_altered(delta, bound=0, status="FEASIBLE"), "raw_objective")
    a = r["objective_accounting"]
    assert r["fallback_reason"] == "candidate_invalid" and r["engineering_failure_reason"] == "invalid_candidate"
    assert (a["discrepancy_class"], a["objective_discrepancy"], a["schedule_feasible"]) == (cls, delta, True)
    assert [e["code"] for e in r["candidate_validation"]["errors"]] == ["OBJECTIVE_MISMATCH"]
    assert r["final"] == r["fallback_schedule"] and r["final_admissible"]


def test_default_claim_rule_is_the_approved_one():
    assert pipeline.OBJECTIVE_CLAIM == "returned_variables"
    with pytest.raises(ValueError, match="unknown objective claim"):
        _run_claim(_altered(), "typo")


def test_valid_exception_keeps_raw_and_verified_values_and_both_gaps():
    r = _run_claim(_altered(1, bound=1, status="FEASIBLE"))
    a = r["objective_accounting"]
    assert r["final_source"] == "cpsat" and not r["engineering_failure"] and a["issues"] == [] and a["exception_invoked"]
    assert (a["raw_solver_objective"], a["objective_at_returned_variables"], a["recomputed_total_tardiness"]) == (4, 3, 3)
    assert r["solver"]["objective"] == 4 and a["consistent"] is False and a["verified_objective"] == 3
    assert a["solver_reported_gap"] == {"absolute": 3, "relative": 0.75} and a["verified_schedule_gap"] == {"absolute": 2, "relative": 0.666667}
    assert a["per_job_agreement"]["agrees"]


REJECTED = {  # name -> (solver, issue that must be reported)
    "optimal_over_reported": (_altered(1), "optimal_objective_inconsistent"),
    "optimal_bound_below": (_altered(0, bound=2), "optimal_bound_inconsistent"),
    "feasible_bound_missing": (_altered(1, status="FEASIBLE", best_bound=None, raw_best_bound=None), "bound_missing_or_not_finite"),
    "feasible_bound_infinite": (_altered(1, status="FEASIBLE", best_bound=None, raw_best_bound="-inf"), "bound_missing_or_not_finite"),
    "feasible_bound_nan": (_altered(1, status="FEASIBLE", raw_best_bound=float("nan")), "bound_missing_or_not_finite"),
    "feasible_bound_above_schedule": (_altered(1, bound=4, status="FEASIBLE"), "bound_above_recomputed_objective"),
    "bound_above_by_a_fraction": (_altered(0, status="FEASIBLE", best_bound=3, raw_best_bound=3.4), "bound_above_recomputed_objective"),
    "under_reported": (_altered(-1, bound=0, status="FEASIBLE"), "objective_under_reported"),
    "unknown_status": (_altered(1, bound=0, status="SOMETHING_NEW"), "status_cannot_have_incumbent"),
    "unknown_with_incumbent": (_altered(1, bound=0, status="UNKNOWN"), "status_cannot_have_incumbent"),
    "legacy_formulation": (_altered(1, bound=0, status="FEASIBLE", tardiness_formulation="legacy_lower_bound"), "exception_needs_exact_formulation"),
    "rounded_field_hides_raw": (_altered(0, bound=0, status="FEASIBLE", raw_objective_value=4.0), "rounded_objective_differs_from_unrounded"),
    "fractional_raw": (_altered(0, bound=0, status="FEASIBLE", raw_objective_value=3.4), "rounded_objective_differs_from_unrounded"),
    "rounded_bound_differs": (_altered(1, status="FEASIBLE", best_bound=0, raw_best_bound=2.0), "rounded_bound_differs_from_unrounded"),
    "objective_not_finite": (_altered(0, bound=0, status="FEASIBLE", objective=None, raw_objective_value="inf"), "objective_missing_or_not_finite"),
    "unrounded_missing": (_altered(1, bound=0, status="FEASIBLE", raw_objective_value=None), "unrounded_solver_values_missing"),
    "variables_missing": (_altered(1, bound=0, status="FEASIBLE", solver_job_tardiness=None), "returned_variables_missing_or_invalid"),
}


@pytest.mark.parametrize("name", REJECTED)
def test_every_other_inconsistency_is_rejected(name):
    solver, issue = REJECTED[name]
    r = _run_claim(solver)
    a = r["objective_accounting"]
    assert issue in a["issues"] and a["exception_invoked"] is False and a["verified_objective"] is None
    assert r["final_source"] == "A" and r["fallback_reason"] == r["engineering_failure_reason"] == "objective_accounting_inconsistent"
    assert r["final_admissible"] and r["final"] == r["fallback_schedule"]


@pytest.mark.parametrize("name", [*REJECTED, "valid_exception", "exact"])
def test_analyzer_judges_every_single_inconsistency_like_the_pipeline(name):
    """Two separately written checks, one verdict. In particular OPTIMAL with a lower bound, which nothing else reveals."""
    solver = {"valid_exception": _altered(1, bound=1, status="FEASIBLE"), "exact": _altered()}.get(name) or REJECTED[name][0]
    r = _run_claim(solver)
    own = _load("analyze_dev").own_incumbent_check(C07["instance"], r["candidate"], r["solver"], "returned_variables", True)
    assert bool(own["problems"]) is bool(r["objective_accounting"]["issues"]) is (name in REJECTED)
    assert own["exception"] is r["objective_accounting"]["exception_invoked"] is (name == "valid_exception")


def test_per_job_check_cannot_be_skipped():
    s = {"status": "OPTIMAL", "objective": 3, "raw_objective_value": 3.0, "best_bound": 3, "raw_best_bound": 3.0, "assignment": {},
         "solver_job_tardiness": {"a": 3}, "tardiness_formulation": "exact"}
    def issues(expected):
        return reschedule_accounting(s, 3, schedule_feasible=True, expected=expected, claim="returned_variables")["issues"]
    assert issues({"a": 3}) == [] and issues(None) == ["per_job_check_missing"]


def test_representation_tolerance_cannot_hide_one_unit():
    assert 0 < accounting.OBJECTIVE_TOLERANCE <= 0.01
    r = _run_claim(_altered(0, bound=0, status="FEASIBLE", raw_objective_value=3.0000001))
    assert not r["engineering_failure"] and not r["objective_accounting"]["exception_invoked"]


def test_no_incumbent_is_legitimate_only_for_the_right_statuses():
    def none(status, objective=None):
        return lambda ctx, d_max, **kw: {"status": status, "objective": objective, "best_bound": None, "assignment": None, "params": {}}
    r = _run_claim(none("UNKNOWN"))
    assert not r["engineering_failure"] and r["objective_accounting"]["incumbent"] is False and r["fallback_reason"] == "no_solution_unknown"
    for status, objective, issue in (("FEASIBLE", None, "incumbent_evidence_missing"), ("OPTIMAL", 3, "incumbent_evidence_missing"),
                                     ("NEW", None, "unrecognised_solver_status"), ("UNKNOWN", 3, "objective_without_incumbent")):
        r = _run_claim(none(status, objective))
        assert issue in r["objective_accounting"]["issues"] and r["engineering_failure_reason"] == "objective_accounting_inconsistent"
    assert _run_claim(none("MODEL_INVALID"))["engineering_failure_reason"] == "model_invalid"


# --- individual tardiness variables -------------------------------------------------------------------------------
@pytest.mark.parametrize("returned,problem", [
    ({"J1": 5, "J2": 8}, None), ([("J1", 5), ("J2", 8)], None),
    ({"J1": 8, "J2": 5}, "wrong_jobs"), ({"J1": 13}, "missing_jobs"), ({"J1": 5, "J2": 8, "J3": 0}, "unexpected_jobs"),
    ({"J1": 5, "J2": -8}, "invalid_values"), ({"J1": 5, "J2": 8.0}, "invalid_values"), ({"J1": True, "J2": 8}, "invalid_values"),
    ({"J1": 5, "J2": None}, "invalid_values"), ([("J1", 5), ("J1", 5), ("J2", 8)], "duplicate_jobs")])
def test_job_level_check(returned, problem):
    c = job_tardiness_check({"J1": 5, "J2": 8}, returned)
    assert c["agrees"] is (problem is None) and (problem is None or c[problem])


def test_expected_tardiness_rejects_duplicate_identities():
    i = {"jobs": [{"id": "a", "due": 1, "ops": [{"id": "x"}]}, {"id": "a", "due": 1, "ops": [{"id": "y"}]}]}
    with pytest.raises(ValueError, match="duplicate"):
        expected_job_tardiness(i, [{"op": "x", "end": 3}, {"op": "y", "end": 4}])
    with pytest.raises(ValueError, match="duplicate"):
        expected_job_tardiness({"jobs": i["jobs"][:1]}, [{"op": "x", "end": 3}, {"op": "x", "end": 3}])


def _edited_jobs(edit):
    def solver(ctx, d_max, **kw):
        s = solve_reschedule(ctx, d_max, **kw)
        return {**s, "solver_job_tardiness": edit(dict(s["solver_job_tardiness"]))}
    return solver


def test_matching_total_with_wrong_jobs_is_rejected_in_both_claim_modes():
    def rotate(v):
        assert len(set(v.values())) > 1
        return dict(zip(v, [*list(v.values())[1:], list(v.values())[0]]))
    for claim in ("returned_variables", "raw_objective"):
        r = _run_claim(_edited_jobs(rotate), claim)
        assert r["candidate_validation"]["valid"]  # the total is right, so only the per-job check can notice
        assert "returned_job_tardiness_incorrect" in r["objective_accounting"]["issues"]
        assert r["final_source"] == "A" and r["engineering_failure_reason"] == "objective_accounting_inconsistent"


def test_slack_and_missing_or_unexpected_jobs_are_rejected():
    def slack(v):
        return {**v, next(iter(v)): v[next(iter(v))] + 1}
    r = _run_claim(_edited_jobs(slack))
    assert r["final_source"] == "A" and r["engineering_failure_reason"] == "invalid_candidate"
    for edit in (lambda v: {k: x for k, x in v.items() if x}, lambda v: {**v, "GHOST": 0}):
        r = _run_claim(_edited_jobs(edit))
        assert r["final_source"] == "A" and "returned_job_tardiness_incorrect" in r["objective_accounting"]["issues"]


# --- original schedules: same rules on the weighted objective ------------------------------------------------------
def test_original_schedule_uses_the_same_integrity_rules():
    x = Instance.from_dict(THREE)
    o = solve_original(x, time_limit=5.0, seed=1)
    K, sol = o["tardiness_weight_K"], {"assignments": o["assignments"]}

    def acc(**kw):
        return original_accounting(THREE, sol, {**o, **kw}, K, schedule_feasible=True, claim="returned_variables")
    base = acc()
    raw, exact = o["objective"], base["reconstructed_weighted_objective"]
    assert base["issues"] == [] and not base["exception_invoked"] and raw == exact == base["verified_objective"]
    over = {"objective": raw + K, "raw_objective_value": float(raw + K)}
    assert acc(**over)["issues"] and "optimal_objective_inconsistent" in acc(**over)["issues"]
    low = {"status": "FEASIBLE", "best_bound": 0, "raw_best_bound": 0.0}
    assert acc(**low, **over)["exception_invoked"] and acc(**low, **over)["verified_objective"] == exact
    jobs = o["solver_job_tardiness"]
    for bad in ({"solver_sum_of_ends": o["solver_sum_of_ends"] + 1}, {"solver_job_tardiness": {}}, {"solver_job_tardiness": None},
                {"solver_job_tardiness": dict(zip(jobs, reversed(jobs.values())))}, {"raw_best_bound": None}, {"raw_objective_value": raw + 1.0}):
        assert acc(**{**low, **bad})["issues"], bad


def test_exact_solver_result_is_accepted_and_consistent():
    r = reschedule(Instance.from_dict(C07["instance"]), C07["original"], C07["outage"], heuristics=("A",))
    assert r["final_source"] == "cpsat" and not r["engineering_failure"] and r["objective_accounting"]["consistent"]
    assert r["objective_accounting"]["tardiness_formulation"] == "exact"


def test_budget_violation_is_rejected_even_with_a_correct_objective():
    """J2 first gives T = 5 but D = 10 > D_max = 2 (see test_candidate_selection)."""
    def solver(ctx, d_max, **kw):
        return {"status": "FEASIBLE", "objective": 5, "best_bound": 0, "assignment": {"J2.1": ("M1", 1), "J1.1": ("M1", 6)},
                "solver_stability": 10, "solver_wall_time_s": 0.0, "params": {}}
    r = reschedule(Instance.from_dict(INADM), INADM_ORIG, INADM_OUT, solver=solver)
    assert "STABILITY_BUDGET_EXCEEDED" in {e["code"] for e in r["candidate_validation"]["errors"]}
    assert r["fallback_reason"] == "candidate_invalid" and r["final_validation"]["metrics"]["total_tardiness"] == 10
    assert r["objective_accounting"]["discrepancy_class"] == "exact" and r["objective_accounting"]["schedule_feasible"] is False


# --- decision rule proposed for replay (not used by the pipeline) -------------------------------------------------
@pytest.mark.parametrize("raw,kw,reason", [
    (11, {}, None), (10, {}, None),                                 # over-reported or exact, improves on 12
    (9, {}, "objective_under_reported"), (11, {"feasible": False}, "candidate_infeasible"),
    (11, {"within_budget": False}, "budget_exceeded"), (12, {"tardiness": 12}, "not_improved"),
    (13, {"tardiness": 13}, "not_improved"), (None, {"tardiness": None}, "no_candidate")])
def test_retrospective_decision(raw, kw, reason):
    a = {"feasible": True, "within_budget": True, "tardiness": 10, "heuristic_tardiness": 12, **kw}
    assert retrospective_decision(raw, **a) == {"accept": reason is None, "reason": reason}


# --- generation ---------------------------------------------------------------------------------------------------
def test_generator_records_accounting_and_keeps_the_legacy_schema():
    new = make_scenario("small", "high", "short", 124, "syn_new", due_profile="tight")
    assert new["generator_version"] == "m2c" and new["tardiness_formulation"] == "exact"
    assert new["original_objective_accounting"]["consistent"] and validate_original(new["instance"], new["original"])["valid"]
    m2 = make_scenario("small", "high", "short", 124, "syn_m2", due_profile="tight", tardiness="legacy_lower_bound")
    m1 = make_scenario("small", "high", "short", 124, "syn_m1", original_objective="legacy_h_plus_1")
    assert m2["generator_version"] == "m2" and "tardiness_formulation" not in m2 and "generator_version" not in m1
    saved = json.loads((ROOT / "instances" / "dev" / "dev_01_small_low_short_standard.json").read_text(encoding="utf-8"))
    assert set(m2) | {"set"} == set(saved)


# --- saved evidence (read only) -----------------------------------------------------------------------------------
def _saved(name):
    return (json.loads((ROOT / "instances" / "dev" / f"{name}.json").read_text(encoding="utf-8")),
            json.loads((ROOT / "evidence" / "m2" / "dev_run" / "results" / f"{name}_result.json").read_text(encoding="utf-8")))


def test_original_evidence_is_unchanged():
    assert rp.evidence_mismatches() == []


def test_evidence_check_detects_a_change(tmp_path):
    (tmp_path / "f").write_text("a")
    man = tmp_path / "m.json"
    man.write_text(json.dumps({"sha256": {"f": "0" * 64, "missing": "0" * 64}}))
    assert rp.evidence_mismatches(tmp_path, man) == ["f", "missing"]


@pytest.mark.parametrize("name,raw,true,h,gain", [("dev_14_medium_high_short_tight", 501, 500, 711, 211 / 16),
                                                  ("dev_16_medium_high_long_tight", 744, 743, 1456, 713 / 16)])
def test_replay_of_the_two_rejected_candidates_without_optimisation(name, raw, true, h, gain, monkeypatch):
    monkeypatch.setattr(cp_model.CpSolver, "solve", lambda *a, **k: pytest.fail("optimizer called"))
    r = rp.replay_scenario(*_saved(name))
    assert (r["raw_candidate_objective"], r["candidate_recomputed_tardiness"], r["T_best_heuristic"]) == (raw, true, h)
    assert r["original_engineering_failure"] == "invalid_candidate" and r["original_improvement_per_job"] == 0
    assert r["replay_decision"] == "accept_candidate" and r["replay_improvement_per_job"] == gain
    assert r["candidate_stability"] <= r["D_max"]


def test_stress_17_original_discrepancy_is_detected():
    sc, _ = _saved("stress_17_large_low_short_standard")
    a = original_accounting(sc["instance"], sc["original"], sc["original_solve"], sc["tardiness_weight_K"])
    assert (a["raw_weighted_objective"], a["tardiness_weight_K"], a["actual_sum_of_operation_ends"]) == (69_514_411, 256_441, 18_900)
    assert (a["implied_solver_tardiness"], a["actual_total_tardiness"], a["implied_tardiness_slack"]) == (271, 263, 8)
    assert a["discrepancy_class"] == "over_reported" and a["reconstructed_weighted_objective"] == 67_462_883
    assert validate_original(sc["instance"], sc["original"])["valid"]


def test_full_replay_matches_the_reviewed_numbers(tmp_path):
    out = json.loads((ROOT / "evidence" / "m2c" / "retrospective_replay.json").read_text(encoding="utf-8"))
    assert out["labels"] == ["POST-HOC RETROSPECTIVE DECISION REPLAY", "NOT AN OFFICIAL RERUN", "NOT HELD-OUT EVIDENCE"]
    rows = [rp.replay_scenario(*_saved(r["id"])) for r in out["per_scenario"]]
    assert rows == out["per_scenario"] and len(rows) == 20
    e = rp.estimate([r["replay_improvement_per_job"] for r in rows if r["set"] == "dev"])
    assert (e["mean"], e["median"], e["n_improved"], e["n_tied"]) == (6.816406, 1.3125, 11, 5)
    assert e["ci95"] == pytest.approx([0.60498, 13.02783], abs=1e-5)
    assert out["stress"]["original_official"] == out["stress"]["retrospective_replay"]


# --- prepared corrected evaluation (never executed here) ----------------------------------------------------------
RUN = ["run", "--reviewed-commit", "a" * 40, "--objective-claim", "returned_variables"]


@pytest.fixture
def launcher(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(run, "OUT", tmp_path / "corrected_eval")
    monkeypatch.setattr(run, "problems", lambda c: [])
    monkeypatch.setattr(run, "snapshot", lambda p: {"available_ram_gib": 4, "free_disk_gib": 50, "available_ram_bytes": 4 * 2**30, "free_disk_bytes": 50 * 2**30})
    for k in ("EV", "RUN", "generation_complete"):
        monkeypatch.setattr(run.run_dev, k, getattr(run.run_dev, k))  # restored after the test
    monkeypatch.setattr(run.run_dev, "main", lambda phase: calls.append((phase, run.run_dev.EV, run.run_dev.RUN, run.run_dev.INST)) or 0)
    return calls


def test_launcher_uses_versioned_output_and_original_instances(launcher):
    assert run.main(["check"]) == 0 and launcher == []
    assert run.main(["run", "--reviewed-commit", "a" * 40, "--objective-claim", "raw_objective"]) == 5 and launcher == []
    assert run.main(RUN) == 0
    assert launcher == [("evaluate", run.OUT, run.OUT / "dev_run", ROOT / "instances" / "dev")]


def test_launcher_refuses_a_second_run_and_a_failed_precondition(launcher, monkeypatch):
    with pytest.raises(SystemExit):
        run.main(["run", "--reviewed-commit", "a" * 40])  # the claim rule must be stated
    monkeypatch.setattr(run, "problems", lambda c: ["x"])
    assert run.main(RUN) == 5
    assert not run.OUT.exists()
    run.OUT.mkdir(parents=True)  # any trace of an attempt blocks, even an empty directory
    assert run.main(RUN) == 3 and run.main(["check"]) == 3 and launcher == []


@pytest.fixture
def rehearsal(tmp_path, monkeypatch):
    """Real run_dev phase, supervisor and worker process, but an empty instance directory: nothing is solved."""
    rd = run.run_dev
    ram = {"gib": 8.0}
    fake = lambda p: {"available_ram_gib": ram["gib"], "free_disk_gib": 50, "available_ram_bytes": int(ram["gib"] * 2**30), "free_disk_bytes": 50 * 2**30}  # noqa: E731
    monkeypatch.setattr(run, "OUT", tmp_path / "corrected_eval")
    monkeypatch.setattr(run, "problems", lambda c: [])
    monkeypatch.setattr(run, "snapshot", lambda p: fake(p) | {"available_ram_bytes": 8 * 2**30})
    monkeypatch.setattr(rd, "snapshot", fake)
    for k in ("EV", "RUN", "generation_complete"):
        monkeypatch.setattr(rd, k, getattr(rd, k))
    (tmp_path / "empty").mkdir()
    monkeypatch.setattr(rd, "INST", tmp_path / "empty")
    return ram


def test_launcher_rehearsal_through_the_real_supervisor(rehearsal):
    assert run.main(RUN) == 0
    rows = [json.loads(x) for x in (run.OUT / "dev_run" / "results.jsonl").read_text().splitlines()]
    sup = json.loads((run.OUT / "dev_run" / "supervision.json").read_text())
    assert len(rows) == 20 and all(r["missing_instance"] for r in rows) and sup["returncode"] == 0 and sup["abort"] is None
    before = {p: p.read_bytes() for p in run.OUT.rglob("*") if p.is_file()}
    assert (run.OUT / "dev_gate_01_evaluate_passed.json") in before and run.main(RUN) == 3
    assert before == {p: p.read_bytes() for p in run.OUT.rglob("*") if p.is_file()}


def test_gate_refusal_is_final(rehearsal):
    rehearsal["gib"] = 2.9
    assert run.main(RUN) == 2 and [p.name for p in run.OUT.iterdir()] == ["dev_gate_01_evaluate_refused.json"]
    rehearsal["gib"] = 8.0
    assert run.main(RUN) == 3 and len(list(run.OUT.iterdir())) == 1


def test_launcher_requires_the_reviewed_commit():
    assert any("reviewed commit" in p for p in run.problems("0" * 40))
    assert run.problems(None) == []


def _corrected(replay):
    return {"per_scenario": [{"id": r["id"], "status": "evaluated_valid", "T_best_heuristic": r["T_best_heuristic"], "D_max": r["D_max"],
                              "T_final": r["replay_T_final"], "solver_status": r["solver_status"],
                              "solver_incumbent_objective": r["candidate_recomputed_tardiness"]} for r in replay["per_scenario"]]}


def test_comparison_separates_accounting_from_reexecution_and_reports_regressions():
    replay = json.loads((ROOT / "evidence" / "m2c" / "retrospective_replay.json").read_text(encoding="utf-8"))
    new = _corrected(replay)
    new["per_scenario"][0]["T_final"] += 5
    c = cmp_.compare(replay, new)
    first, d14 = c["per_scenario"][0], c["per_scenario"][13]
    assert first["versus_replay"] == "regression" and first["reexecution_effect"] == -5 and first["accounting_effect"] == 0
    assert (d14["accounting_effect"], d14["reexecution_effect"], d14["versus_official"], d14["versus_replay"]) == (211, 0, "win", "tie")
    assert c["dev"]["versus_replay_regression"] == [first["id"]] and c["dev"]["n_comparable"] == 16
    new["per_scenario"][1]["D_max"] += 1
    with pytest.raises(ValueError, match="not comparable"):
        cmp_.compare(replay, new)


# --- pipeline, worker, independent analyzer and comparison together -------------------------------------------------
def _fault(name):
    """Solver whose record is falsified in one way. Each must be judged identically by pipeline and analyzer."""
    def solver(ctx, d_max, **kw):
        s = solve_reschedule(ctx, d_max, **kw)
        T, v = s["objective"], s["solver_job_tardiness"]
        first = next(iter(v))
        if name != "none":
            s.update(status="FEASIBLE", best_bound=0, raw_best_bound=0.0)
        up = {"objective": T + 2, "raw_objective_value": T + 2.0}
        s.update({"none": {}, "stale": up, "under": {"objective": T - 1, "raw_objective_value": T - 1.0},
                  "no_bound": {**up, "best_bound": None, "raw_best_bound": None}, "high_bound": {**up, "best_bound": T + 1, "raw_best_bound": T + 1.0},
                  "optimal": {**up, "status": "OPTIMAL", "best_bound": T, "raw_best_bound": float(T)}, "rounding": {"raw_objective_value": T + 2.0},
                  "slack": {**up, "solver_job_tardiness": {**v, first: v[first] + 2}},
                  "job_missing": {"solver_job_tardiness": {k: x for k, x in v.items() if k != first}},
                  "legacy": {**up, "tardiness_formulation": "legacy_lower_bound"}}[name])
        return s
    return solver


FAULTS = ("none", "stale", "under", "no_bound", "high_bound", "optimal", "rounding", "slack", "job_missing", "legacy")


@pytest.fixture(scope="module")
def faulty_run(tmp_path_factory):
    """20 synthetic scenarios through the real worker; scenario k gets fault k mod 10, in the budgeted solve and the diagnostic."""
    import test_analyze_dev as ta
    root = tmp_path_factory.mktemp("faults")
    (root / "inst").mkdir()
    (root / "gen").mkdir()
    log = []
    for k in range(20):
        sc = ta._scenario(k)
        (root / "inst" / f"{sc['id']}.json").write_text(json.dumps(sc))
        log.append({"id": sc["id"], "ok": True, "orig_status": "FEASIBLE", "orig_tardiness": sc["original_metrics"]["total_tardiness"], "outage": sc["outage"]})
    (root / "inst" / "generation_log.jsonl").write_text("\n".join(map(json.dumps, log)))
    w, k = _load("dev_worker"), {"i": -1}

    def resched(*a, **kw):
        k["i"] += 1
        return reschedule(*a, solver=_fault(FAULTS[k["i"] % 10]), **kw)
    w.dev_scenarios, w.reschedule = (lambda: iter(ta.PLAN)), resched
    w.solve_reschedule = lambda *a, **kw: _fault(FAULTS[k["i"] % 10])(*a, **kw)
    assert w.evaluate(root / "inst", root / "ev" / "dev_run") == 0
    for d in (root / "gen", root / "ev" / "dev_run"):
        (d / "supervision.json").write_text(json.dumps(ta.CLEAN))
    return root, ta.PLAN


def _analyze(root, plan, claim="returned_variables"):
    code = _load("analyze_dev").main(["--evidence-dir", str(root / "ev"), "--instances-dir", str(root / "inst"), "--generation-dir", str(root / "gen"),
                                      "--out-dir", str(root / "out"), "--objective-claim", claim], plan)
    return code, json.loads((root / "out" / "dev_analysis.json").read_text())


def test_pipeline_and_independent_analyzer_agree_on_every_fault(faulty_run):
    code, out = _analyze(*faulty_run)
    recs = out["per_scenario"]
    primary = [x for x in out["integrity_issues"] if not x["code"].startswith("diagnostic_")]
    assert primary == [] and all(r["status"] == "evaluated_valid" for r in recs) and out["dev"]["n_observations"] == 16
    assert {x["code"] for x in out["integrity_issues"]} == {"diagnostic_unconstrained_inconsistent"} and code == 1
    for k, r in enumerate(recs):
        fault = FAULTS[k % 10]
        assert r["exception_invoked"] is (fault == "stale") is r["unconstrained_exception_invoked"], r["id"]
        want = None if fault in ("none", "stale") else "invalid_candidate" if fault == "slack" else "objective_accounting_inconsistent"
        if fault == "job_missing" and r["engineering_failure_reason"] == "invalid_candidate":
            want = "invalid_candidate"  # the omitted job was tardy, so the total is wrong as well
        assert r["engineering_failure_reason"] == want, (r["id"], fault)
        assert bool(r["accounting_problems"]) is (want is not None) is bool(r["unconstrained_accounting_problems"])
        if want:
            assert r["T_final"] == r["T_best_heuristic"] and r["verified_objective"] is None and r["budget_cost"] is None
    stale = recs[1]
    assert stale["verified_objective"] == stale["solver_incumbent_objective"] - 2 == stale["unconstrained_verified_objective"] or stale["budget_cost"] is None
    assert stale["solver_absolute_gap"] == stale["verified_absolute_gap"] + 2 and stale["budget_cost"] is None
    assert (faulty_run[0] / "out" / "dev_objective_accounting.csv").is_file()


@pytest.mark.parametrize("path,value", [("exception_invoked", True), ("issues", []), ("verified_objective", 1), ("recomputed_total_tardiness", 99),
                                        ("raw_solver_objective", 0), ("unrounded_best_bound", None), ("per_job_agreement", {"agrees": True})])
def test_analyzer_detects_a_falsified_accounting_record(faulty_run, path, value):
    import test_analyze_dev as ta
    an = _load("analyze_dev")
    f = faulty_run[0] / "ev" / "dev_run" / "results" / f"{ta.IDS[8]}_result.json"  # fault job_missing
    d = json.loads(f.read_text())
    sc = json.loads((faulty_run[0] / "inst" / f"{ta.IDS[8]}.json").read_text())
    assert [c for c, _ in an.check_result(sc, d, d["summary"])[1] if not c.startswith("diagnostic_")] == []
    assert d["result"]["objective_accounting"][path] != value
    d["result"]["objective_accounting"][path] = value
    assert "objective_accounting_record_mismatch" in [c for c, _ in an.check_result(sc, d, d["summary"])[1]]


def test_analyzer_detects_a_bad_incumbent_that_was_accepted(faulty_run):
    """The solver record is made invalid afterwards; the recorded acceptance must not be trusted."""
    import test_analyze_dev as ta
    an = _load("analyze_dev")
    name = next(i for k, i in enumerate(ta.IDS) if FAULTS[k % 10] == "stale")
    d = json.loads((faulty_run[0] / "ev" / "dev_run" / "results" / f"{name}_result.json").read_text())
    sc = json.loads((faulty_run[0] / "inst" / f"{name}.json").read_text())
    d["result"]["solver"]["status"] = d["result"]["objective_accounting"]["solver_status"] = d["summary"]["solver_status"] = "OPTIMAL"
    codes = [c for c, _ in an.check_result(sc, d, d["summary"])[1]]
    assert {"objective_accounting_record_mismatch", "engineering_record_inconsistent", "fallback_record_inconsistent"} <= set(codes)


def test_budget_cost_needs_a_consistent_budgeted_optimum(faulty_run):
    import test_analyze_dev as ta
    an = _load("analyze_dev")
    for k in (0, 10):  # both solves are genuinely OPTIMAL
        d = json.loads((faulty_run[0] / "ev" / "dev_run" / "results" / f"{ta.IDS[k]}_result.json").read_text())
        sc = json.loads((faulty_run[0] / "inst" / f"{ta.IDS[k]}.json").read_text())
        assert an.check_result(sc, d, d["summary"])[0]["budget_cost"] is not None
        d["result"]["solver"]["raw_best_bound"] -= 1
        d["result"]["solver"]["best_bound"] -= 1
        assert an.check_result(sc, d, d["summary"])[0]["budget_cost"] is None


def test_analyzer_requires_the_authorised_claim_rule(faulty_run):
    _, out = _analyze(*faulty_run, claim="raw_objective")
    assert out["dev"]["n_observations"] == 0 and "objective_claim_not_as_authorised" in {x["code"] for x in out["integrity_issues"]}


def test_comparison_command_reports_raw_and_verified_values(faulty_run):
    root, plan = faulty_run
    _, out = _analyze(root, plan)
    rows = [{"id": r["id"], "set": r["set"], "n_jobs": r["n_jobs"], "T_best_heuristic": r["T_best_heuristic"], "D_max": r["D_max"],
             "original_T_final": r["T_best_heuristic"], "replay_T_final": r["T_best_heuristic"], "solver_status": "OPTIMAL",
             "raw_candidate_objective": r["recomputed_candidate_objective"]} for r in out["per_scenario"]]
    z = {"original_official": {}, "retrospective_replay": {}}
    (root / "replay.json").write_text(json.dumps({"per_scenario": rows, "dev": z, "stress": z}))
    args = ["--replay", str(root / "replay.json"), "--corrected", str(root / "out" / "dev_analysis.json"), "--out", str(root / "cmp.json")]
    assert cmp_.main(args) == 1  # scenarios 6 and 16 claim OPTIMAL with an inconsistent objective: reported as a conflict
    c = json.loads((root / "cmp.json").read_text())
    stale = c["per_scenario"][1]
    assert c["dev"]["accepted_exceptions"] == [plan[1][0], plan[11][0]] and stale["solver_incumbent_objective"] == stale["verified_objective"] + 2
    assert stale["accounting_effect"] == 0 and stale["reexecution_effect"] == stale["T_official"] - stale["T_corrected"]
    assert set(c["dev"]["optimum_conflicts"]) == {plan[5][0], plan[15][0]} and cmp_.main(args) == 3  # never overwritten


def test_unconstrained_diagnostic_uses_the_same_accounting(tmp_path):
    """Real worker on a synthetic scenario; then the analyzer reads the new record next to a separate generation record."""
    w = _load("dev_worker")
    sc = make_scenario("small", "high", "short", 125, "syn_diag", due_profile="tight")
    sc["set"] = "dev"
    (tmp_path / "i").mkdir()
    (tmp_path / "i" / "syn_diag.json").write_text(json.dumps(sc))
    w.dev_scenarios = lambda: iter([("syn_diag",)])
    assert w.evaluate(tmp_path / "i", tmp_path / "r") == 0
    d = json.loads((tmp_path / "r" / "results" / "syn_diag_result.json").read_text())
    a, s = d["unconstrained_diagnostic"]["objective_accounting"], d["summary"]
    assert a["objective_at_returned_variables"] == a["recomputed_total_tardiness"] and s["unconstrained_objective"] == a["raw_solver_objective"]
    assert d["unconstrained_diagnostic"]["solver"]["status"] == "OPTIMAL" and a["consistent"]
    assert s["unconstrained_objective_discrepancy"] == 0 and s["diagnostic_engineering_failure"] is False
    assert s["tardiness_formulation"] == "exact" and s["objective_discrepancy"] in (0, None)


def test_analyzer_accepts_a_separate_generation_record(tmp_path):
    """Compatibility with the saved M2 evidence: same instances and results, generation record passed explicitly."""
    import shutil
    an = _load("analyze_dev")
    ev = tmp_path / "ev"
    shutil.copytree(ROOT / "evidence" / "m2" / "dev_run", ev / "dev_run")
    base, _ = an.analyze(ROOT / "evidence" / "m2", ROOT / "instances" / "dev")
    out, _ = an.analyze(ev, ROOT / "instances" / "dev", None, ROOT / "evidence" / "m2" / "dev_generation")
    assert out["dev"] == base["dev"] and out["stress"] == base["stress"] and out["verdict"] == base["verdict"]
