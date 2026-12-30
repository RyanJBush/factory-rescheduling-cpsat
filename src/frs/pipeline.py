"""End-to-end rescheduling decision (Milestone 2, Candidate C).

Per instance:
  1. Baseline A (original-order right-shift repair) is generated and independently validated.
  2. D_max = D(A), so A is admissible by construction.
  3. Baseline B (EDD flexible dispatch) is generated and independently validated.
  4. B is admissible iff it is valid and D(B) <= D_max. Its unrestricted metrics are always reported.
  5. The best admissible heuristic minimises (total tardiness, stability, A before B); it is the
     operational fallback and the CP-SAT solution hint. (A hint is only a starting point offered to the
     solver; it is not a guaranteed incumbent.)
  6. CP-SAT minimises total tardiness subject to D <= D_max.
  7. The candidate is independently validated against the claimed objective, stability and D_max.
  8. The candidate is returned only if it is valid, admissible and STRICTLY lower in total tardiness than
     the best admissible heuristic; otherwise that heuristic is returned and the reason recorded.

Engineering outcome (kept separate from the operational fallback): an invalid solver candidate,
MODEL_INVALID, INFEASIBLE (the budgeted model is always feasible because A satisfies it) or an invalid
Baseline B is an ENGINEERING FAILURE. The fallback is still returned for operational continuity, but
``engineering_failure`` is set so that no benchmark can report it as a success. Ordinary fallbacks
(``not_improved``, ``no_solution_unknown`` i.e. time limit without a solution) are not engineering failures.

Objective accounting (Milestone 2C): ``objective_accounting`` keeps the raw solver objective and bound next to the
tardiness recomputed from the candidate. OBJECTIVE_CLAIM selects the value the validator compares with it:
  "returned_variables"  (default since M2C) the total of the solver's returned tardiness variables. It must equal
                        the recomputed tardiness, every job must be right, and the reported objective, bound and
                        status must be consistent. Only a FEASIBLE incumbent of the exact model whose reported
                        objective is too high is tolerated, and that is recorded (accounting.assess_incumbent).
  "raw_objective"       (legacy and comparison) CP-SAT's objective_value; any difference invalidates the candidate.
Any accounting issue rejects the candidate (``objective_accounting_inconsistent``) and is an engineering failure.

``heuristics=("A",)`` reproduces the Milestone 1 behaviour exactly (A is the only fallback and hint).
"""
from __future__ import annotations

import time

from .accounting import OBJECTIVE_CLAIMS, claimed_total_tardiness, expected_job_tardiness, reschedule_accounting
from .dispatch import edd_dispatch
from .model import Instance
from .outage import assemble, classify
from .repair import right_shift
from .solver import solve_reschedule
from .validator import validate_revised

HEURISTICS = {"A": right_shift, "B": edd_dispatch}


class RepairInvalid(RuntimeError):
    pass


class FinalScheduleInadmissible(RuntimeError):
    pass


def _moves(original: dict, schedule: dict) -> dict:
    orig = {a["op"]: a for a in original["assignments"]}
    resch = [e for e in schedule["executions"] if e["status"] == "rescheduled"]
    return {"reassigned": sum(e["machine"] != orig[e["op"]]["machine"] for e in resch),
            "moved": sum(e["start"] != orig[e["op"]]["start"] for e in resch)}


OBJECTIVE_CLAIM = "returned_variables"


def reschedule(instance: Instance, original: dict, outage: dict, *, time_limit: float = 2.0, seed: int = 12345,
               workers: int = 1, use_hint: bool = True, solver=solve_reschedule, objective_claim: str | None = None,
               heuristics: tuple[str, ...] = ("A", "B")) -> dict:
    """``solver`` is injectable only so tests can simulate solver failure modes."""
    objective_claim = objective_claim or OBJECTIVE_CLAIM
    if objective_claim not in OBJECTIVE_CLAIMS:
        raise ValueError(f"unknown objective claim {objective_claim!r}")
    if not heuristics or heuristics[0] != "A" or set(heuristics) - set(HEURISTICS):
        raise ValueError("heuristics must start with 'A' (it defines D_max) and be drawn from A, B")
    t0 = time.perf_counter()
    inst_d = instance.to_dict()
    ctx = classify(instance, original, outage)

    baselines, failure = {}, None
    for name in heuristics:
        t_h = time.perf_counter()
        sched = HEURISTICS[name](ctx)
        runtime = time.perf_counter() - t_h
        val = validate_revised(inst_d, original, outage, sched)
        if name == "A":
            if not val["valid"]:
                raise RepairInvalid(val["errors"])
            d_max = val["metrics"]["stability"]  # D_max = D(A)
        admissible = val["valid"] and val["metrics"]["stability"] <= d_max
        if name != "A" and not val["valid"] and failure is None:
            failure = f"baseline_{name.lower()}_invalid"
        baselines[name] = {"schedule": sched, "validation": val, "valid": val["valid"], "admissible": admissible,
                           "total_tardiness": val["metrics"].get("total_tardiness"),
                           "stability": val["metrics"].get("stability"), "runtime_s": runtime,
                           **(_moves(original, sched) if val["valid"] else {})}
    admissible = [n for n in heuristics if baselines[n]["admissible"]]
    best = min(admissible, key=lambda n: (baselines[n]["total_tardiness"], baselines[n]["stability"], heuristics.index(n)))
    fb_sched, fb_val = baselines[best]["schedule"], baselines[best]["validation"]
    hint = {e["op"]: (e["machine"], e["start"]) for e in fb_sched["executions"] if e["status"] == "rescheduled"}

    sol = solver(ctx, d_max, time_limit=time_limit, seed=seed, workers=workers, hint=hint if use_hint else None)
    candidate, cand_val, reason, cand_feasible, expected = None, None, None, None, None
    if sol["assignment"] is not None:
        candidate = assemble(ctx, sol["assignment"])
        cand_feasible = validate_revised(inst_d, original, outage, candidate, d_max=d_max)["valid"]  # no solver claims
        claim = claimed_total_tardiness(sol, objective_claim)
        cand_val = validate_revised(inst_d, original, outage, candidate,
                                    claimed={**({} if claim is None else {"total_tardiness": claim}),
                                             "stability": sol["solver_stability"]},
                                    d_max=d_max)
        if not cand_val["valid"]:
            reason, failure = "candidate_invalid", "invalid_candidate"
        if cand_val["metrics"]:
            expected = expected_job_tardiness(inst_d, candidate["executions"])
        if reason is None and cand_val["metrics"]["total_tardiness"] >= fb_val["metrics"]["total_tardiness"]:
            reason = "not_improved"
    else:
        reason = "no_solution_" + sol["status"].lower()
        if sol["status"] == "MODEL_INVALID":
            failure = "model_invalid"
        elif sol["status"] == "INFEASIBLE":
            failure = "suspected_model_error_infeasible"  # Baseline A satisfies the same constraints

    accounting = reschedule_accounting(sol, cand_val["metrics"].get("total_tardiness") if cand_val else None,
                                       schedule_feasible=cand_feasible, expected=expected, claim=objective_claim)
    if accounting["issues"]:
        if candidate is not None and reason != "candidate_invalid":  # integrity is judged before improvement
            reason = "objective_accounting_inconsistent"
        failure = failure or "objective_accounting_inconsistent"
    fallback = reason is not None
    final = fb_sched if fallback else candidate
    final_val = fb_val if fallback else cand_val
    check = validate_revised(inst_d, original, outage, final, d_max=d_max)
    if not check["valid"]:
        raise FinalScheduleInadmissible(check["errors"])
    return {
        "classification": ctx.status,
        "reschedulable": list(ctx.U),
        "heuristics": list(heuristics),
        "baselines": baselines,
        "repair": baselines["A"]["schedule"], "repair_validation": baselines["A"]["validation"],
        "d_max": d_max,
        "best_heuristic": best,
        "fallback_schedule": fb_sched,
        "solver": {k: v for k, v in sol.items() if k != "assignment"},
        "candidate": candidate, "candidate_validation": cand_val, "objective_accounting": accounting,
        "fallback_used": fallback, "fallback_reason": reason,
        "final_source": best if fallback else "cpsat",
        "engineering_failure": failure is not None, "engineering_failure_reason": failure,
        "suspected_model_error": failure in ("model_invalid", "suspected_model_error_infeasible"),
        "final": final, "final_validation": final_val, "final_admissible": check["valid"],
        "final_moves": _moves(original, final),
        "end_to_end_s": time.perf_counter() - t0,
    }
