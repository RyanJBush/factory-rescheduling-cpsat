"""Objective accounting: solver-reported values next to values recomputed from the schedule (Milestone 2C).

Pure functions; no solver import. Raw solver values are never replaced, rounded into agreement or dropped:
each record keeps the raw value, the recomputed value and their difference (raw - recomputed).

  exact          raw == recomputed
  over_reported  raw >  recomputed  (the schedule is better than claimed)
  under_reported raw <  recomputed  (the schedule is worse than claimed; always a material integrity failure)

Two separate causes of over-reporting exist in solves that stop before proving optimality:
  returned_variables_above_schedule  the returned tardiness variables carry slack; possible only with the legacy
                                     lower bound T >= C - due
  reported_objective_stale           the returned variables are exact, but CP-SAT's objective_value is higher than
                                     the objective evaluated at those variables (observed with presolve on; the internal
                                     reason is a hypothesis, see the M2C amendment). The exact constraint does not
                                     prevent this.
"""
from __future__ import annotations

import math

OBJECTIVE_CLAIMS = ("returned_variables", "raw_objective")
KNOWN_STATUSES = ("OPTIMAL", "FEASIBLE", "UNKNOWN", "INFEASIBLE", "MODEL_INVALID")
# Objectives are integers below 2**53, so a double holds them exactly. The tolerance only absorbs floating-point
# representation of the unrounded solver values; it is 1000 times smaller than a one-unit discrepancy.
OBJECTIVE_TOLERANCE = 1e-3


def discrepancy_class(raw, recomputed) -> str:
    if raw is None or recomputed is None:
        return "not_applicable"
    return "exact" if raw == recomputed else "over_reported" if raw > recomputed else "under_reported"


def discrepancy_cause(raw, at_variables, recomputed) -> str | None:
    """Explain raw vs recomputed using the objective evaluated at the solver's returned variables."""
    if raw is None or recomputed is None or (raw == recomputed and at_variables in (None, recomputed)):
        return None
    if raw < recomputed or at_variables is None or at_variables < recomputed or raw < at_variables:
        return "unexplained"
    return "returned_variables_above_schedule" if at_variables > recomputed else "reported_objective_stale"


def _number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def expected_job_tardiness(instance: dict, rows: list) -> dict:
    """{job: max(0, completion - due)} from schedule rows ({"op", "end"}). Duplicate jobs or operations are an error."""
    end = {r["op"]: r["end"] for r in rows}
    out = {j["id"]: max(0, end[j["ops"][-1]["id"]] - j["due"]) for j in instance["jobs"]}
    if len(end) != len(rows) or len(out) != len(instance["jobs"]):
        raise ValueError("duplicate job or operation identity")
    return out


def job_tardiness_check(expected: dict, returned) -> dict:
    """Compare every returned tardiness variable with its independently computed value (dict, or (job, value) pairs)."""
    pairs = list(returned.items()) if isinstance(returned, dict) else [tuple(p) for p in returned]
    got = dict(pairs)
    valid = {j: isinstance(v, int) and not isinstance(v, bool) and v >= 0 for j, v in got.items()}
    out = {"missing_jobs": sorted(set(expected) - set(got)), "unexpected_jobs": sorted(set(got) - set(expected)),
           "duplicate_jobs": sorted({j for j, _ in pairs if sum(k == j for k, _ in pairs) > 1}),
           "invalid_values": sorted(j for j in got if not valid[j]),
           "wrong_jobs": sorted(j for j in expected if j in got and valid[j] and got[j] != expected[j])}
    return {"agrees": not any(out.values()), **out}


def assess_incumbent(*, status, objective, raw_objective, bound, raw_bound, at_variables, recomputed, per_job, feasible,
                     formulation, claim) -> dict:
    """Integrity of one incumbent. Any entry in ``issues`` is an engineering failure and rejects the candidate.

    ``objective``/``bound`` are the rounded fields, ``raw_*`` the unrounded solver values. Under "returned_variables"
    a FEASIBLE incumbent with a too high reported objective is tolerated only if nothing else is wrong. Under
    "raw_objective" (legacy) any difference is an issue, and evidence that old records lack is not demanded.
    """
    if claim not in OBJECTIVE_CLAIMS:
        raise ValueError(f"unknown objective claim {claim!r}")
    strict, issues = claim == "returned_variables", []

    def flag(bad, code):
        if bad:
            issues.append(code)

    flag(status not in ("OPTIMAL", "FEASIBLE"), "status_cannot_have_incumbent")
    flag(feasible is not True, "schedule_not_feasible")
    flag(recomputed is None, "recomputed_objective_missing")
    flag(strict and (raw_objective is None or raw_bound is None), "unrounded_solver_values_missing")
    obj = objective if raw_objective is None else raw_objective
    bnd = bound if raw_bound is None else raw_bound
    flag(not _number(obj), "objective_missing_or_not_finite")
    flag(not _number(bnd) and (strict or bnd is not None), "bound_missing_or_not_finite")
    if _number(obj):
        flag(not _number(objective) or abs(obj - objective) > OBJECTIVE_TOLERANCE, "rounded_objective_differs_from_unrounded")
    if _number(bnd):
        flag(not _number(bound) or bound != round(bnd), "rounded_bound_differs_from_unrounded")
    flag(strict and at_variables is None, "returned_variables_missing_or_invalid")
    flag(at_variables is not None and at_variables != recomputed, "returned_variables_differ_from_schedule")
    flag(strict and per_job is None, "per_job_check_missing")  # never skipped silently
    flag(per_job is not None and not per_job["agrees"], "returned_job_tardiness_incorrect")
    invoked = False
    if recomputed is not None:
        flag(_number(bnd) and bnd > recomputed + OBJECTIVE_TOLERANCE, "bound_above_recomputed_objective")
        diff = obj - recomputed if _number(obj) else 0
        if status == "OPTIMAL":
            flag(abs(diff) > OBJECTIVE_TOLERANCE, "optimal_objective_inconsistent")
            flag(_number(bnd) and abs(bnd - recomputed) > OBJECTIVE_TOLERANCE, "optimal_bound_inconsistent")
        flag(diff < -OBJECTIVE_TOLERANCE, "objective_under_reported")
        if diff > OBJECTIVE_TOLERANCE:
            flag(not strict, "claim_rule_allows_no_exception")
            flag(formulation != "exact", "exception_needs_exact_formulation")
            invoked = not issues
            flag(not invoked, "objective_over_reported_without_valid_exception")
    return {"issues": issues, "exception_invoked": invoked}


def _gap(value, bound) -> dict | None:
    if not (_number(value) and _number(bound)):
        return None
    return {"absolute": value - bound, "relative": round((value - bound) / max(1, abs(value)), 6)}


def _integrity(claim, per_job, **kw) -> dict:
    a = assess_incumbent(per_job=per_job, claim=claim, **kw)
    ok, bound = not a["issues"], kw["bound"] if kw["raw_bound"] is None else kw["raw_bound"]
    raw = kw["objective"] if kw["raw_objective"] is None else kw["raw_objective"]
    return {"objective_claim": claim, **a, "per_job_agreement": per_job,
            "unrounded_objective": kw["raw_objective"], "unrounded_best_bound": kw["raw_bound"],
            "verified_objective": kw["recomputed"] if ok else None, "solver_reported_gap": _gap(raw, bound),
            "verified_schedule_gap": _gap(kw["recomputed"], bound) if ok else None}


def _returned_total(per_job) -> int | None:
    """Sum of the returned tardiness variables; None if they are absent or not all integers."""
    values = None if per_job is None else list(per_job.values())
    return sum(values) if values is not None and all(isinstance(v, int) and not isinstance(v, bool) for v in values) else None


def claimed_total_tardiness(sol: dict, claim: str):
    """Tardiness the validator holds the solver to under a claim rule; None if the evidence for it is absent."""
    return sol["objective"] if claim == "raw_objective" else _returned_total(sol.get("solver_job_tardiness"))


def reschedule_accounting(sol: dict, recomputed_tardiness: int | None, *, schedule_feasible: bool | None,
                          expected: dict | None = None, claim: str | None = None) -> dict:
    """Record for a rescheduling solve (objective = total tardiness), budgeted or unconstrained.

    ``schedule_feasible`` is the independent validator's verdict on the schedule itself, without the solver's
    claims. ``expected`` is the per-job tardiness of that schedule. Without ``claim`` (historical records, replay)
    only the plain comparison is made; missing historical variables are never inferred.
    """
    raw, bound, per_job = sol.get("objective"), sol.get("best_bound"), sol.get("solver_job_tardiness")
    at_vars = _returned_total(per_job)
    cls = discrepancy_class(raw, recomputed_tardiness)
    bound_ok = None if bound is None or recomputed_tardiness is None else bound <= recomputed_tardiness
    rec = {"tardiness_formulation": sol.get("tardiness_formulation"), "solver_status": sol.get("status"),
           "raw_solver_objective": raw, "objective_at_returned_variables": at_vars, "recomputed_total_tardiness": recomputed_tardiness,
           "objective_discrepancy": None if cls == "not_applicable" else raw - recomputed_tardiness,
           "discrepancy_class": cls, "discrepancy_cause": discrepancy_cause(raw, at_vars, recomputed_tardiness),
           "solver_best_bound": bound, "bound_not_above_recomputed": bound_ok, "schedule_feasible": schedule_feasible,
           "consistent": None if cls == "not_applicable" else cls == "exact" and bound_ok is not False}
    if claim is None:
        return rec
    if sol.get("assignment") is None:  # no incumbent: legitimate only for statuses that cannot have one
        bad = [c for c, x in (("incumbent_evidence_missing", sol.get("status") in ("OPTIMAL", "FEASIBLE")),
                              ("unrecognised_solver_status", sol.get("status") not in KNOWN_STATUSES),
                              ("objective_without_incumbent", raw is not None)) if x]
        return {**rec, "incumbent": False, "objective_claim": claim, "issues": bad, "exception_invoked": False,
                "per_job_agreement": None, "verified_objective": None, "solver_reported_gap": None, "verified_schedule_gap": None}
    check = None if per_job is None or expected is None else job_tardiness_check(expected, per_job)
    return {**rec, "incumbent": True, **_integrity(
        claim, check, status=sol.get("status"), objective=raw, raw_objective=sol.get("raw_objective_value"), bound=bound,
        raw_bound=sol.get("raw_best_bound"), at_variables=at_vars, recomputed=recomputed_tardiness,
        feasible=schedule_feasible, formulation=sol.get("tardiness_formulation"))}


def original_accounting(instance: dict, original: dict, solve: dict, weight_k: int, *, schedule_feasible: bool | None = None,
                        claim: str | None = None) -> dict:
    """Record for an original-schedule solve (weighted objective K * sum_j T_j + sum_o E_o).

    With ``claim`` the same integrity rules as for rescheduling apply to the weighted objective (prospective use).
    """
    expected = expected_job_tardiness(instance, original["assignments"])
    tardiness, ends = sum(expected.values()), sum(a["end"] for a in original["assignments"])
    raw, exact = solve.get("objective"), weight_k * tardiness + ends
    cls = discrepancy_class(raw, exact)
    slack = None if raw is None else (raw - exact) / weight_k
    var_t, var_e = solve.get("total_tardiness"), solve.get("solver_sum_of_ends")  # not stored in M1/M2 files
    at_vars = None if var_t is None else weight_k * var_t + (ends if var_e is None else var_e)
    rec = {"solver_status": solve.get("status"), "tardiness_weight_K": weight_k, "raw_weighted_objective": raw,
           "actual_total_tardiness": tardiness, "actual_sum_of_operation_ends": ends,
           "reconstructed_weighted_objective": exact, "objective_discrepancy": None if raw is None else raw - exact,
           "implied_solver_tardiness": None if raw is None else (raw - ends) / weight_k,
           "implied_tardiness_slack": slack, "objective_at_returned_variables": at_vars, "discrepancy_class": cls,
           "discrepancy_cause": discrepancy_cause(raw, at_vars, exact) if at_vars is not None else
           None if cls in ("exact", "not_applicable") else "returned_variables_not_recorded", "solver_best_bound": solve.get("best_bound"),
           "consistent": None if raw is None else cls == "exact"}
    if claim is None:
        return rec
    per_job = solve.get("solver_job_tardiness")
    check = None if per_job is None else job_tardiness_check(expected, per_job)
    return {**rec, **_integrity(claim, check, status=solve.get("status"), objective=raw, raw_objective=solve.get("raw_objective_value"),
                                bound=solve.get("best_bound"), raw_bound=solve.get("raw_best_bound"),
                                at_variables=at_vars if per_job is not None else None, recomputed=exact, feasible=schedule_feasible,
                                formulation=solve.get("tardiness_formulation"))}


def retrospective_decision(raw_objective, *, feasible: bool, within_budget: bool, tardiness: int | None,
                           heuristic_tardiness: int) -> dict:
    """Decision a policy would take if a saved candidate were judged on its recomputed tardiness.

    PROPOSAL / REPLAY ONLY: the pipeline does not call this. Everything stays strict except one case: an
    over-reported objective on a schedule that is independently feasible and within budget does not by itself
    reject the schedule. An under-reported objective always rejects it.
    """
    if raw_objective is None:
        return {"accept": False, "reason": "no_candidate"}
    if not feasible:
        return {"accept": False, "reason": "candidate_infeasible"}
    if not within_budget:
        return {"accept": False, "reason": "budget_exceeded"}
    if discrepancy_class(raw_objective, tardiness) == "under_reported":
        return {"accept": False, "reason": "objective_under_reported"}
    if tardiness >= heuristic_tardiness:
        return {"accept": False, "reason": "not_improved"}
    return {"accept": True, "reason": None}
