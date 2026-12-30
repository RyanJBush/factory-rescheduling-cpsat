"""Pure statistics and classification helpers for the Milestone 2 development analysis.

No I/O and no imports from the rest of ``frs``. Nothing here is used by the solver, the generator or the
pipeline. The interval is the pre-registered two-sided 95% Student t-interval (docs/DEV_EVALUATION_PLAN.md,
section 4); Milestone 2 has at most 20 scenarios, so n = 2..20 is covered.
"""
from __future__ import annotations

import math
import statistics

# Two-sided 95% critical values t_{0.975, df}, standard table to 3 decimals. df = 15 (2.131) is the value
# named in the plan. tests/test_devstats.py checks every entry by integrating the t density numerically.
T975 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228,
        11: 2.201, 12: 2.179, 13: 2.160, 14: 2.145, 15: 2.131, 16: 2.120, 17: 2.110, 18: 2.101, 19: 2.093}


def mean_ci(xs: list, n_planned: int) -> dict:
    """Mean, sample SD and 95% t-interval over the available valid pairs. The reason is always stated if absent."""
    n = len(xs)
    out = {"n": n, "n_planned": n_planned, "complete": n == n_planned, "mean": None, "sd": None, "df": None,
           "t_critical": None, "ci95": None, "estimability": "not_estimable", "note": None}
    if n == 0:
        out["note"] = "no valid paired observations: mean and interval are undefined"
        return out
    out["mean"] = round(statistics.fmean(xs), 6)
    if n == 1:
        out.update(estimability="mean_only", note="n = 1: the sample SD and a t-interval need at least 2 observations")
        return out
    if n - 1 not in T975:
        raise ValueError(f"n = {n} is outside the Milestone 2 range 2..20")
    m, sd, t = statistics.fmean(xs), statistics.stdev(xs), T975[n - 1]
    h = t * sd / math.sqrt(n)
    out.update(sd=round(sd, 6), df=n - 1, t_critical=t, ci95=[round(m - h, 6), round(m + h, 6)], estimability="estimable")
    notes = []
    if sd == 0:
        notes.append("zero sample variance: the interval collapses to the mean and does not express real certainty")
    if n != n_planned:
        notes.append(f"conditional on {n} valid pairs of {n_planned} planned; the other scenarios are not assumed to be zero")
    out["note"] = "; ".join(notes) or None
    return out


def relative_gap(status: str | None, objective, bound) -> dict:
    """Optimality gap of the SOLVER INCUMBENT (not of the final fallback-protected schedule).

    Minimisation convention: gap = (objective - best_bound) / max(1, |objective|). Total tardiness is a
    non-negative integer, so the denominator is the objective itself unless the objective is 0.
    A gap is reported only for OPTIMAL and FEASIBLE with an incumbent and a consistent bound.
    """
    out = {"absolute": None, "relative": None, "status": None}
    if status in ("UNKNOWN", "INFEASIBLE", "MODEL_INVALID"):
        out["status"] = "inconsistent_incumbent_present" if objective is not None else f"no_incumbent_{status.lower()}"
    elif status not in ("OPTIMAL", "FEASIBLE"):
        out["status"] = "unrecognised_solver_status"
    elif objective is None:
        out["status"] = "inconsistent_missing_objective"
    elif bound is None:
        out["status"] = "missing_bound"
    elif bound > objective:
        out["status"] = "inconsistent_bound_above_objective"
    elif status == "OPTIMAL" and bound != objective:
        out["status"] = "inconsistent_optimal_with_gap"
    else:
        gap = objective - bound
        out.update(absolute=gap, relative=round(gap / max(1, abs(objective)), 6),
                   status="proven_optimal" if status == "OPTIMAL" else "gap_available")
    return out


def classify_original_solve(solve: dict) -> dict:
    """Which limit ended the original-schedule solve, judged only from its saved fields.

    confirmed_wall_cap : FEASIBLE, deterministic time below its budget AND wall time at or above the cap
    suspected_wall_cap : FEASIBLE and either both limits were reached, or only the wall time is close (>= 95%)
    deterministic_limit: FEASIBLE, deterministic budget reached, wall time below the cap (reproducible case)
    not_limited        : OPTIMAL
    undetermined       : anything the saved evidence cannot settle. FEASIBLE alone never implies the wall cap.
    """
    st = solve.get("status")
    det, det_lim = solve.get("deterministic_time"), solve.get("deterministic_limit")
    wall, cap = solve.get("solver_wall_time_s"), solve.get("time_limit_s")
    if st == "OPTIMAL":
        cls, why = "not_limited", "solver proved optimality"
    elif st != "FEASIBLE":
        cls, why = "undetermined", f"unexpected original status {st!r}"
    elif None in (det, det_lim, wall, cap):
        cls, why = "undetermined", "required timing fields are missing"
    elif det >= det_lim and wall < cap:
        cls, why = "deterministic_limit", "deterministic budget reached before the wall cap"
    elif det >= det_lim:
        cls, why = "suspected_wall_cap", "both limits were reached; the first one cannot be established"
    elif wall >= cap:
        cls, why = "confirmed_wall_cap", "wall cap reached with deterministic budget unused"
    elif wall >= 0.95 * cap:
        cls, why = "suspected_wall_cap", "deterministic budget unused and wall time within 5% of the cap"
    else:
        cls, why = "undetermined", "neither saved limit was reached"
    return {"class": cls, "reason": why, "status": st, "deterministic_time": det, "deterministic_limit": det_lim,
            "wall_s": wall, "wall_cap_s": cap,
            "regeneration_may_differ": cls in ("confirmed_wall_cap", "suspected_wall_cap", "undetermined")}
