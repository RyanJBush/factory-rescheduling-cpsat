"""Independent analysis of the Milestone 2 development run (docs/DEV_EVALUATION_PLAN.md section 4).

Every pre-registered scenario is accounted for, whether or not it produced a result. Schedule metrics are
recomputed from the raw schedules with (a) the independent validator and (b) an own calculation. Observations
that fail a check are reported and kept out of the aggregates; missing ones are never replaced by zero.
Corrections relative to the first version: docs/M2_ANALYSIS_AMENDMENT_2026-12-29.md.

Writes dev_analysis.json and dev_per_scenario.csv (one row per PLANNED scenario) to --out-dir.
Results are DEVELOPMENT results, not held-out evidence.

Exit code: 0 complete and clean | 1 integrity failure | 3 incomplete or not started
           4 complete, but with documented generation or engineering failures
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from frs import policy  # noqa: E402
from frs.devplan import dev_scenarios  # noqa: E402
from frs.devstats import classify_original_solve, mean_ci, relative_gap  # noqa: E402
from frs.validator import validate_original, validate_revised  # noqa: E402

EXIT_OK, EXIT_INTEGRITY, EXIT_INCOMPLETE, EXIT_WITH_FAILURES = 0, 1, 3, 4
# Mutually exclusive final statuses; the counts always sum to the planned count.
STATUSES = ("evaluated_valid", "integrity_failure", "generation_failed", "generation_not_started",
            "generation_interrupted", "generation_not_reached", "evaluation_not_started", "evaluation_interrupted",
            "evaluation_not_reached", "incomplete_evaluation_evidence", "missing_evidence", "contradictory_evidence")
UNACCOUNTED = ("incomplete_evaluation_evidence", "missing_evidence", "contradictory_evidence")
SETTLED = ("evaluated_valid", "integrity_failure", "generation_failed")
FACTORS = ("size", "flexibility", "outage_level", "due_profile")
CSV_FIELDS = (
    "id", "set", *FACTORS, "seed", "generation_status", "status", "status_reason", "in_primary_statistics",
    "integrity_issues", "invalid_schedules", "n_jobs", "T_A", "T_B", "T_best_heuristic", "T_final", "best_heuristic",
    "D_max", "D_B", "D_final", "B_admissible", "B_over_budget_ratio", "budget_utilisation",
    "improvement_per_job_vs_best_heuristic", "improvement_per_job_vs_A", "heuristic_matches_final",
    "solver_status", "solver_incumbent_objective", "solver_best_bound", "solver_absolute_gap", "solver_relative_gap",
    "solver_gap_status", "final_source", "fallback_used", "fallback_reason", "engineering_failure",
    "engineering_failure_reason", "unconstrained_status", "unconstrained_objective", "budget_cost",
    "final_reassigned", "final_moved", "solver_wall_s", "end_to_end_s", "A_runtime_s", "B_runtime_s",
    "n_reschedulable", "n_interrupted", "orig_status", "orig_tardiness", "orig_termination",
    "orig_deterministic_time", "orig_wall_s")
CLAIM_FIELDS = (  # dev_objective_accounting.csv, written only for runs that recorded a claim rule
    "id", "set", "status", "solver_status", "solver_incumbent_objective", "solver_best_bound", "solver_absolute_gap", "objective_claim", "objective_at_returned_variables", "recomputed_candidate_objective", "verified_objective",
    "objective_discrepancy", "discrepancy_cause", "per_job_tardiness_agrees", "exception_invoked", "accounting_problems",
    "verified_absolute_gap", "verified_relative_gap", "unconstrained_verified_objective", "unconstrained_exception_invoked",
    "unconstrained_accounting_problems")


# ---- loading ----------------------------------------------------------------------------------------------
def _reject_constant(name):
    raise ValueError(f"non-finite number {name}")


def load_json(path: Path):
    """Return (object, None), or (None, reason) for an unreadable file."""
    try:
        obj = json.loads(path.read_text(encoding="utf-8"), parse_constant=_reject_constant)
        return (obj, None) if isinstance(obj, dict) else (None, "not a JSON object")
    except (OSError, ValueError) as exc:
        return None, f"unreadable: {type(exc).__name__}"


def load_jsonl(path: Path) -> tuple[dict, list]:
    """Return ({id: [rows]}, [problems])."""
    rows, problems = {}, []
    if not path.exists():
        return rows, problems
    for k, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line, parse_constant=_reject_constant)
            rows.setdefault(row["id"], []).append(row)
        except (ValueError, KeyError, TypeError):
            problems.append(f"{path.name} line {k} is unreadable")
    return rows, problems


def phase_state(directory: Path, has_output: bool) -> dict:
    """State of one supervised phase: not_started, completed, aborted, failed, or interrupted/unreadable record."""
    sup = directory / "supervision.json"
    if not sup.exists():
        if not has_output:
            return {"state": "not_started", "reason": "no output and no supervision record", "resources": None}
        return {"state": "interrupted", "reason": "output exists without a supervision record", "resources": None}
    rec, err = load_json(sup)
    if rec is None or "returncode" not in rec or "abort" not in rec:
        return {"state": "supervision_unreadable", "reason": err or "required fields missing", "resources": None}
    if rec["abort"] is not None:
        state, reason = "aborted", str(rec["abort"])
    elif rec["returncode"] != 0:
        log = directory / "worker_stdout.log"
        tail = [x for x in log.read_text(errors="replace").splitlines() if x.strip()][-1:] if log.exists() else []
        state, reason = "failed", f"worker exit code {rec['returncode']}" + (f": {tail[0][:200]}" if tail else "")
    else:
        state, reason = "completed", None
    return {"state": state, "reason": reason,
            "resources": {"returncode": rec["returncode"], "abort": rec["abort"], "abort_level": rec.get("abort_level"),
                          "wall_s": rec.get("wall_s"), **(rec.get("sampling") or {})}}


# ---- independent checks -----------------------------------------------------------------------------------
def own_metrics(inst, original, outage, sched):
    """Own calculation of (T, D, moved, reassigned). U is re-derived from the outage, not from status labels."""
    orig = {a["op"]: a for a in original["assignments"]}
    ex = {e["op"]: e for e in sched["executions"]}
    t_o = outage["start"]
    U = [o for o, a in orig.items() if a["end"] > t_o and (a["start"] >= t_o or a["machine"] == outage["machine"])]
    T = sum(max(0, ex[j["ops"][-1]["id"]]["end"] - j["due"]) for j in inst["jobs"])
    return (T, sum(abs(ex[o]["start"] - orig[o]["start"]) for o in U),
            sum(ex[o]["start"] != orig[o]["start"] for o in U), sum(ex[o]["machine"] != orig[o]["machine"] for o in U))


def check_scenario(plan: dict, sc: dict, log_row: dict | None) -> list:
    """Saved scenario vs the pre-registered plan, the generation log and the independent validator."""
    bad = []
    cfg = sc["generator_config"]
    seen = {"id": sc["id"], "set": sc["set"], "seed": sc["seed"], "due_profile": sc["due_profile"],
            **{k: cfg[k] for k in ("size", "flexibility", "outage_level")}}
    bad += [("scenario_metadata_mismatch", f"{k}: saved {seen[k]!r}, planned {plan[k]!r}") for k in seen if seen[k] != plan[k]]
    if sc["original_objective"] != "lexicographic":
        bad.append(("scenario_metadata_mismatch", "original objective is not lexicographic"))
    v = validate_original(sc["instance"], sc["original"])
    if not v["valid"]:
        bad.append(("original_schedule_invalid", str(v["errors"][:2])))
    elif v["metrics"] != sc["original_metrics"]:
        bad.append(("original_metrics_mismatch", "saved original metrics differ from the recomputed ones"))
    if log_row is not None and v["valid"]:
        expect = {"orig_status": sc["original_solve"]["status"], "orig_tardiness": v["metrics"]["total_tardiness"],
                  "outage": sc["outage"]}
        bad += [("generation_log_mismatch", k) for k, x in expect.items() if log_row.get(k) != x]
    return bad


def own_incumbent_check(inst: dict, sched: dict | None, s: dict, claim: str, feasible: bool) -> dict:
    """Own judgement of a solver record, written independently of frs.accounting (which is never imported here).

    Everything is recomputed from the raw schedule and the unrounded solver values. "problems" non-empty means the
    incumbent must have been rejected. "exception" is True only for an over-reported FEASIBLE incumbent that is
    right in every other respect.
    """
    status, obj, bnd, per_job = s["status"], s.get("raw_objective_value"), s.get("raw_best_bound"), s.get("solver_job_tardiness")
    if sched is None:
        bad = [] if status in ("UNKNOWN", "INFEASIBLE", "MODEL_INVALID") and s["objective"] is None else ["no_incumbent_record_invalid"]
        return {"problems": bad, "exception": False, "T": None, "returned": None, "per_job_ok": None}
    ends = {e["op"]: e["end"] for e in sched["executions"]}
    true = {j["id"]: max(0, ends[j["ops"][-1]["id"]] - j["due"]) for j in inst["jobs"]}
    T = sum(true.values())
    ints = isinstance(per_job, dict) and all(type(v) is int for v in per_job.values())
    returned = sum(per_job.values()) if ints else None
    per_job_ok = ints and per_job == true
    if claim == "raw_objective":  # legacy rule: older or simulated records may lack the unrounded values
        obj, bnd = s["objective"] if obj is None else obj, s["best_bound"] if bnd is None else bnd
    real = lambda v: type(v) in (int, float) and math.isfinite(v)  # noqa: E731
    bad = []
    if not feasible:
        bad.append("infeasible")
    if status not in ("OPTIMAL", "FEASIBLE"):
        bad.append("status")
    if not per_job_ok and (claim == "returned_variables" or per_job is not None):
        bad.append("per_job")
    if not real(obj) or not real(bnd):
        bad.append("values_missing")
        return {"problems": bad, "exception": False, "T": T, "returned": returned, "per_job_ok": per_job_ok}
    if s["objective"] is None or s["best_bound"] is None or abs(obj - s["objective"]) > 1e-3 or round(bnd) != s["best_bound"]:
        bad.append("rounding")
    if bnd > T + 1e-3:
        bad.append("bound")
    if obj < T - 1e-3:
        bad.append("under_reported")
    if status == "OPTIMAL" and (abs(obj - T) > 1e-3 or abs(bnd - T) > 1e-3):
        bad.append("optimal")
    over = obj > T + 1e-3
    if over and not (claim == "returned_variables" and status == "FEASIBLE" and s.get("tardiness_formulation") == "exact"):
        bad.append("over_reported")
    return {"problems": bad, "exception": over and not bad, "T": T, "returned": returned, "per_job_ok": per_job_ok}


def accounting_record_errors(rec: dict | None, own: dict, s: dict, claim: str) -> list:
    """Fields of the recorded accounting that contradict the raw evidence."""
    if rec is None:
        return ["record missing"]
    agree = rec.get("per_job_agreement")
    want = {"objective_claim": claim, "solver_status": s["status"], "raw_solver_objective": s["objective"],
            "solver_best_bound": s["best_bound"], "tardiness_formulation": s.get("tardiness_formulation"),
            "recomputed_total_tardiness": own["T"], "objective_at_returned_variables": own["returned"],
            "exception_invoked": own["exception"], "verified_objective": None if own["problems"] else own["T"],
            "objective_discrepancy": None if own["T"] is None or s["objective"] is None else s["objective"] - own["T"]}
    if own["T"] is not None:
        want |= {"unrounded_objective": s.get("raw_objective_value"), "unrounded_best_bound": s.get("raw_best_bound")}
    out = [k for k, v in want.items() if rec.get(k, "absent") != v]
    if bool(rec.get("issues")) != bool(own["problems"]):
        out.append("issues")
    if own["per_job_ok"] is not None and s.get("solver_job_tardiness") is not None and (agree or {}).get("agrees") != own["per_job_ok"]:
        out.append("per_job_agreement")
    return out


def check_result(sc: dict, d: dict, row: dict) -> tuple[dict, list, list]:
    """Return (metrics, issues, invalid schedule names). Codes starting with diagnostic_ do not touch the primary."""
    bad, invalid = [], []

    def need(ok, code, detail=""):
        if not ok:
            bad.append((code, detail))

    r, s = d["result"], d["result"]["solver"]
    need(d["scenario"] == sc, "result_scenario_differs_from_saved_scenario")
    need(d["summary"] == row, "summary_row_differs_from_result_file")
    inst, orig, out = sc["instance"], sc["original"], sc["outage"]
    n = len(inst["jobs"])

    def metrics(name, sched, **kw):
        v = validate_revised(inst, orig, out, sched, **kw)
        if not v["valid"]:
            invalid.append(name)
            return None, v
        m = own_metrics(inst, orig, out, sched)
        need(m[:2] == (v["metrics"]["total_tardiness"], v["metrics"]["stability"]), "validator_own_metric_mismatch", name)
        return m, v

    # Baselines and h*
    A, B = r["baselines"]["A"], r["baselines"]["B"]
    mA, vA = metrics("A", A["schedule"])
    mB, _ = metrics("B", B["schedule"])
    if mA is None:
        return {}, bad + [("baseline_a_invalid", str(vA["errors"][:2]))], invalid
    d_max = mA[1]
    b_adm = mB is not None and mB[1] <= d_max
    h = "B" if b_adm and (mB[0], mB[1]) < (mA[0], mA[1]) else "A"
    mh, h_sched = (mB, B["schedule"]) if h == "B" else (mA, A["schedule"])
    for name, m, rec, adm in (("A", mA, A, True), ("B", mB, B, b_adm)):
        need(rec["valid"] == (m is not None) and rec["admissible"] == adm, "recorded_admissibility_mismatch", name)
        if m is not None:
            need((rec["total_tardiness"], rec["stability"]) == m[:2], "recorded_baseline_metrics_mismatch", name)
    need(r["d_max"] == d_max == row["d_max"], "budget_mismatch", f"recorded {r['d_max']}, recomputed {d_max}")
    need(r["best_heuristic"] == h == row["best_heuristic"], "best_heuristic_mismatch",
         f"recorded {r['best_heuristic']}, recomputed {h}")
    need(r["fallback_schedule"] == h_sched, "fallback_schedule_is_not_best_heuristic")

    # Solver incumbent
    gap = relative_gap(s["status"], s["objective"], s["best_bound"])
    rec = r.get("objective_accounting")  # absent in the original M2 run: judged by the original rule, unchanged
    claim = "raw_objective" if rec is None else rec.get("objective_claim")
    p = s.get("params", {})
    need((p.get("num_workers"), p.get("random_seed"), p.get("max_time_in_seconds"))
         == (policy.SOLVER_WORKERS, policy.SOLVER_SEED, policy.SOLVER_TIME_LIMIT_S), "solver_parameters_differ_from_policy")
    cand, mc = r["candidate"], None
    own = {"problems": [], "exception": False, "returned": None}
    if rec is not None:
        need(claim in ("raw_objective", "returned_variables"), "unknown_objective_claim", str(claim))
        free = cand is not None and validate_revised(inst, orig, out, cand, d_max=d_max)["valid"]
        own = own_incumbent_check(inst, cand, s, claim, free)
        wrong = accounting_record_errors(rec, own, s, claim)
        need(not wrong, "objective_accounting_record_mismatch", ", ".join(wrong))
    # A bad solver record is an integrity failure of the evidence unless the pipeline had to reject it and did
    # (the fallback and engineering checks below verify that).
    if not own["problems"]:
        need(not gap["status"].startswith(("inconsistent", "unrecognised")), "solver_record_inconsistent", gap["status"])
        need((cand is None) == (s["objective"] is None), "candidate_and_objective_disagree")
    if cand is not None:
        held_to = s["objective"] if claim == "raw_objective" else own["returned"]
        mc, _ = metrics("candidate", cand, d_max=d_max, claimed={
            **({} if held_to is None else {"total_tardiness": held_to}), "stability": s.get("solver_stability")})

    # Final schedule, fallback and engineering classification
    mf, vf = metrics("final", r["final"])
    if mf is None:
        bad.append(("final_schedule_invalid", str(vf["errors"][:2])))
    else:
        need(mf[1] <= d_max, "final_exceeds_disruption_budget", f"D = {mf[1]} > {d_max}")
        need(mf[0] <= mh[0], "final_worse_than_best_heuristic", f"T = {mf[0]} > {mh[0]}")
        need((row["final_total_tardiness"], row["final_stability"], row["final_moved"], row["final_reassigned"]) == mf,
             "recorded_final_metrics_mismatch")
    if cand is None:
        reason = "no_solution_" + str(s["status"]).lower()
    elif mc is None:
        reason = "candidate_invalid"
    elif own["problems"]:
        reason = "objective_accounting_inconsistent"
    else:
        reason = "not_improved" if mc[0] >= mh[0] else None
    need((r["fallback_used"], r["fallback_reason"]) == (reason is not None, reason), "fallback_record_inconsistent",
         f"recorded {r['fallback_used']}/{r['fallback_reason']}, expected {reason}")
    need(r["final"] == (h_sched if reason else cand) and r["final_source"] == (h if reason else "cpsat"),
         "final_source_inconsistent", f"recorded {r['final_source']}")
    eng = ("invalid_candidate" if cand is not None and mc is None else
           {"MODEL_INVALID": "model_invalid", "INFEASIBLE": "suspected_model_error_infeasible"}.get(s["status"])
           or ("baseline_b_invalid" if mB is None else None)
           or ("objective_accounting_inconsistent" if own["problems"] else None))
    need((r["engineering_failure"], r["engineering_failure_reason"]) == (eng is not None, eng),
         "engineering_record_inconsistent", f"recorded {r['engineering_failure_reason']}, expected {eng}")
    for key in ("fallback_used", "fallback_reason", "final_source", "engineering_failure", "engineering_failure_reason"):
        need(row[key] == r[key], "summary_field_mismatch", key)
    need((row["solver_status"], row["solver_objective"], row["solver_best_bound"])
         == (s["status"], s["objective"], s["best_bound"]), "summary_field_mismatch", "solver")

    # Unconstrained diagnostic: never a comparator, so a problem here is reported but does not void the pair
    un, us = d["unconstrained_diagnostic"]["solver"], d["unconstrained_diagnostic"]["schedule"]
    un_own = {"problems": [], "exception": False, "T": None}
    if rec is None:
        un_ok = us is None or metrics("unconstrained", us, claimed={"total_tardiness": un["objective"]})[0] is not None
    else:
        un_m = None if us is None else metrics("unconstrained", us)[0]
        un_own = own_incumbent_check(inst, us, un, claim, un_m is not None)
        wrong = accounting_record_errors(d["unconstrained_diagnostic"].get("objective_accounting"), un_own, un, claim)
        un_ok = not wrong and not un_own["problems"]
    both_opt = s["status"] == un["status"] == "OPTIMAL" and not own["problems"] and not un_own["problems"]
    if both_opt and un_ok:
        un_ok = un["objective"] <= s["objective"]
    need(un_ok, "diagnostic_unconstrained_inconsistent")

    m = {"T_A": mA[0], "D_max": d_max, "T_B": mB and mB[0], "D_B": mB and mB[1], "B_admissible": b_adm,
         "B_over_budget_ratio": round(mB[1] / d_max, 3) if mB and d_max else None, "best_heuristic": h,
         "T_best_heuristic": mh[0], "n_jobs": n,
         "solver_incumbent_objective": s["objective"], "solver_best_bound": s["best_bound"], "solver_status": s["status"],
         "solver_absolute_gap": gap["absolute"], "solver_relative_gap": gap["relative"], "solver_gap_status": gap["status"],
         "final_source": r["final_source"], "fallback_used": r["fallback_used"], "fallback_reason": r["fallback_reason"],
         "unconstrained_status": un["status"], "unconstrained_objective": un["objective"],
         "budget_cost": s["objective"] - un["objective"] if both_opt and un_ok else None,
         "solver_wall_s": row["solver_wall_s"], "end_to_end_s": row["end_to_end_s"],
         "A_runtime_s": A["runtime_s"], "B_runtime_s": B["runtime_s"],
         "n_reschedulable": vA["metrics"]["reschedulable"], "n_interrupted": vA["metrics"]["interrupted"]}
    if rec is not None:
        verified = None if own["problems"] else own["T"]
        m.update(objective_claim=claim, objective_at_returned_variables=own["returned"], recomputed_candidate_objective=own["T"],
                 verified_objective=verified, objective_discrepancy=rec["objective_discrepancy"], discrepancy_cause=rec["discrepancy_cause"],
                 per_job_tardiness_agrees=own["per_job_ok"], exception_invoked=own["exception"], accounting_problems=own["problems"],
                 verified_absolute_gap=None if verified is None or s["best_bound"] is None else verified - s["best_bound"],
                 verified_relative_gap=None if verified is None else relative_gap(s["status"], verified, s["best_bound"])["relative"],
                 unconstrained_verified_objective=None if un_own["problems"] else un_own["T"],
                 unconstrained_exception_invoked=un_own["exception"], unconstrained_accounting_problems=un_own["problems"])
    if mf is not None:
        m.update(T_final=mf[0], D_final=mf[1], final_moved=mf[2], final_reassigned=mf[3],
                 budget_utilisation=round(mf[1] / d_max, 4) if d_max else None,
                 improvement_per_job_vs_best_heuristic=(mh[0] - mf[0]) / n, improvement_per_job_vs_A=(mA[0] - mf[0]) / n,
                 heuristic_matches_final=mh[0] == mf[0])
    return m, bad, invalid


# ---- accounting ------------------------------------------------------------------------------------------
def absent_status(k: int, recorded: list, eligible: list, state: str) -> str:
    """Why plan position k has no record. Workers run in plan order, so after an interruption the first
    eligible scenario after the last recorded one was probably in flight (an inference, labelled as such)."""
    if state == "not_started":
        return "not_started"
    last = max((i for i, has in enumerate(recorded) if has), default=-1)
    if state == "completed" or k < last:
        return "missing"
    return "interrupted" if k == min(i for i in range(last + 1, len(recorded)) if eligible[i]) else "not_reached"


def account(plan: list, inst_dir: Path, ev: Path, gen_dir: Path | None = None, run_dir: Path | None = None) -> tuple[list, dict, list]:
    run = run_dir or ev / "dev_run"  # run_dir: Milestone 3 batches
    gen_log, problems = load_jsonl(inst_dir / "generation_log.jsonl")
    summary, p2 = load_jsonl(run / "results.jsonl")
    problems += p2
    inst_files = {p.stem: p for p in inst_dir.glob("*.json")}
    res_files = {p.stem.removesuffix("_result"): p for p in (run / "results").glob("*.json")}
    gen = phase_state(gen_dir or ev / "dev_generation", inst_dir.exists())
    evl = phase_state(run, run.exists())
    ids = [p["id"] for p in plan]
    if len(set(ids)) != len(ids):
        raise ValueError("planned scenario IDs are not unique")
    global_issues = [{"code": "unexpected_id", "detail": f"{src}: {x}"}
                     for src, xs in (("generation log", gen_log), ("scenario files", inst_files),
                                     ("evaluation summary", summary), ("result files", res_files))
                     for x in sorted(set(map(str, xs)) - set(ids))]
    gen_rec = [i in gen_log or i in inst_files for i in ids]
    evl_rec = [i in summary or i in res_files for i in ids]
    has_file = [i in inst_files for i in ids]
    recs = []
    for k, plan_row in enumerate(plan):
        i = plan_row["id"]
        logs, rows = gen_log.get(i, []), summary.get(i, [])
        rec = {**plan_row, "generation_status": None, "status": None, "status_reason": None, "issues": [],
               "invalid_schedules": [], "engineering_failure": None, "engineering_failure_reason": None,
               "attempted": False, "attempt_inferred": False}
        issues, reason, sc = rec["issues"], None, None
        if len(logs) > 1:
            issues.append(("duplicate_generation_record", f"{len(logs)} log rows"))
        if len(rows) > 1:
            issues.append(("duplicate_evaluation_record", f"{len(rows)} summary rows"))
        log = logs[0] if logs else None

        # generation
        if log is None and i not in inst_files:
            g = absent_status(k, gen_rec, [True] * len(plan), gen["state"])
            reason = gen["reason"] or "generation completed without any record of this scenario"
        elif log is not None and not log.get("ok"):
            g, reason = "failed", log.get("error") or "no error recorded"
            if i in inst_files:
                g = "contradictory"
                issues.append(("contradictory_generation_record", "logged as failed, but a scenario file exists"))
        elif i not in inst_files:
            g, reason = "missing", "logged as generated, but the scenario file is missing"
        else:
            sc, err = load_json(inst_files[i])
            if sc is None:
                g, reason = "missing", f"scenario file {err}"
            else:
                try:
                    found = check_scenario(plan_row, sc, log)
                except (KeyError, TypeError, ValueError, AttributeError) as exc:
                    found = [("scenario_file_malformed", repr(exc)[:120])]
                    sc = None
                issues += found
                g = "inconsistent" if found else "generated"
                if log is None:
                    g, reason = "missing", "scenario file exists without a generation log row"
        rec["generation_status"] = g
        if sc is not None:
            c = classify_original_solve(sc["original_solve"])
            rec.update(orig_status=c["status"], orig_tardiness=sc["original_metrics"].get("total_tardiness"),
                       orig_termination=c["class"], orig_deterministic_time=c["deterministic_time"], orig_wall_s=c["wall_s"],
                       original_solve=c)

        # evaluation
        row = rows[0] if rows else None
        real_row = row is not None and not row.get("missing_instance")
        has_result = i in res_files
        rec["attempted"] = real_row or has_result
        if has_result and sc is not None and real_row:
            d, err = load_json(res_files[i])
            if d is None:
                status, reason = "incomplete_evaluation_evidence", f"result file {err}"
            else:
                try:  # kept visible even if a later check rejects the observation
                    rec["engineering_failure"] = d["result"]["engineering_failure"]
                    rec["engineering_failure_reason"] = d["result"]["engineering_failure_reason"]
                    m, found, rec["invalid_schedules"] = check_result(sc, d, row)
                    rec.update(m)
                    issues += found
                except (KeyError, TypeError, ValueError, AttributeError, IndexError) as exc:
                    issues.append(("result_file_malformed", repr(exc)[:120]))
                primary_bad = [c for c, _ in issues if not c.startswith("diagnostic_")]
                if g == "missing":
                    status = "missing_evidence"
                else:
                    status = "integrity_failure" if primary_bad else "evaluated_valid"
                    reason = "; ".join(dict.fromkeys(primary_bad)) or None
        elif rec["attempted"]:
            if sc is None:
                status, reason = "contradictory_evidence", "evaluation output exists without a usable scenario file"
                issues.append(("contradictory_evaluation_record", reason))
            else:
                status = "incomplete_evaluation_evidence"
                reason = "result file without a summary row" if has_result else "summary row without a result file"
        elif g == "failed":
            status = "generation_failed"
            if row is None and evl["state"] == "completed":
                issues.append(("contradictory_evaluation_record", "evaluation completed without a missing_instance row"))
        elif g in ("not_started", "interrupted", "not_reached"):
            status = "generation_" + g
        elif g == "missing":
            status = "missing_evidence"
        elif row is not None:  # missing_instance row although the file exists
            status, reason = "contradictory_evidence", "evaluation reported a missing instance, but the file exists"
            issues.append(("contradictory_evaluation_record", reason))
        else:
            e = absent_status(k, evl_rec, has_file, evl["state"])
            status = "missing_evidence" if e == "missing" else "evaluation_" + e
            reason = evl["reason"] or "evaluation completed without any record of this scenario"
            if e == "interrupted":
                rec["attempted"] = rec["attempt_inferred"] = True
                reason += " (probably in flight; inferred from execution order)"
        if status not in ("evaluated_valid", "integrity_failure") and any(not c.startswith("diagnostic_") for c, _ in issues):
            status, reason = "contradictory_evidence", "; ".join(dict.fromkeys(c for c, _ in issues))
        rec.update(status=status, status_reason=reason, in_primary_statistics=status == "evaluated_valid")
        recs.append(rec)
    return recs, {"generation": gen, "evaluation": evl}, global_issues + [
        {"code": "unreadable_log_line", "detail": x} for x in problems]


# ---- aggregation -----------------------------------------------------------------------------------------
def describe_group(P: list) -> dict:
    x = [p["improvement_per_job_vs_best_heuristic"] for p in P]
    return {"n": len(x), "mean_improvement_per_job": round(statistics.fmean(x), 6) if x else None,
            "median_improvement_per_job": round(statistics.median(x), 6) if x else None,
            "n_strict_improvement": sum(v > 0 for v in x), "n_tie": sum(v == 0 for v in x)}


def accounting(R: list) -> dict:
    by = Counter(r["status"] for r in R)
    attempted = sum(r["attempted"] for r in R)
    return {"planned": len(R), "generated": sum(r["generation_status"] == "generated" for r in R),
            "generation_failed": sum(r["generation_status"] == "failed" for r in R),
            "evaluation_attempted": attempted, "evaluation_attempted_of_which_inferred": sum(r["attempt_inferred"] for r in R),
            "evaluated_successfully": by["evaluated_valid"], "evaluation_failed": attempted - by["evaluated_valid"],
            "missing_or_unaccounted": sum(by[s] for s in UNACCOUNTED),
            "not_started_or_not_reached": sum(by[s] for s in STATUSES if s.endswith(("_not_started", "_not_reached"))),
            "engineering_failures": sum(r["engineering_failure"] is True for r in R),
            "scenarios_with_invalid_schedule": sum(bool(r["invalid_schedules"]) for r in R),
            "status_counts": {s: by[s] for s in STATUSES}}


def summarise(R: list, role: str) -> dict:
    P = [r for r in R if r["in_primary_statistics"]]
    n = len(R)

    def count(key, value=True):
        return sum(p[key] == value for p in P)

    gaps = [p["solver_relative_gap"] for p in P if p["solver_gap_status"] == "gap_available"]
    ratios = [p["B_over_budget_ratio"] for p in P if p["B_over_budget_ratio"] is not None]
    return {
        "role": role, "accounting": accounting(R), "n_observations": len(P),
        "paired_improvement_per_job_vs_best_admissible_heuristic":
            mean_ci([p["improvement_per_job_vs_best_heuristic"] for p in P], n),
        "paired_improvement_per_job_vs_A_NOT_EVIDENCE": mean_ci([p["improvement_per_job_vs_A"] for p in P], n),
        "engineering_failure_ids_inside_statistics": [p["id"] for p in P if p["engineering_failure"]],
        "n_cpsat_strictly_better_than_best_heuristic": sum(p["T_final"] < p["T_best_heuristic"] for p in P),
        "n_heuristic_matches_final": count("heuristic_matches_final"),
        "n_heuristic_matches_and_cpsat_optimal": sum(p["heuristic_matches_final"] and p["solver_status"] == "OPTIMAL" for p in P),
        "n_B_admissible": count("B_admissible"), "n_best_heuristic_B": count("best_heuristic", "B"),
        "B_over_budget_ratio": {"n": len(ratios), "min": min(ratios, default=None), "max": max(ratios, default=None),
                                "median": statistics.median(ratios) if ratios else None},
        "n_cpsat_optimal_within_2s": count("solver_status", "OPTIMAL"),
        "solver_status_counts": dict(sorted(Counter(p["solver_status"] for p in P).items())),
        "solver_incumbent_relative_gap": {
            "subject": "CP-SAT incumbent, not the final fallback-protected schedule",
            "convention": "(objective - best_bound) / max(1, |objective|), minimisation",
            "status_counts": dict(sorted(Counter(p["solver_gap_status"] for p in P).items())),
            "n_unproven_with_gap": len(gaps), "max": max(gaps, default=None),
            "mean": round(statistics.fmean(gaps), 6) if gaps else None},
        "n_zero_tardiness": {k: count(k, 0) for k in ("T_A", "T_B", "T_best_heuristic", "T_final")},
        "fallback": {"n": len(P), "no_fallback": count("fallback_used", False), "fallback_used": count("fallback_used"),
                     "reasons": dict(sorted(Counter(p["fallback_reason"] for p in P if p["fallback_used"]).items()))},
        "engineering_failure_reasons_all_evaluated": dict(sorted(Counter(
            str(r["engineering_failure_reason"] or "reason_not_recorded") for r in R if r["engineering_failure"]).items())),
        "original_solve_termination": dict(sorted(Counter(r["orig_termination"] for r in R if r.get("orig_termination")).items())),
        "budget_cost_when_both_optimal": [p["budget_cost"] for p in P if p["budget_cost"] is not None],
        "max_solver_wall_s": max((p["solver_wall_s"] for p in P), default=None),
        "max_end_to_end_s": max((p["end_to_end_s"] for p in P), default=None),
        "mean_improvement_per_job_by_factor": {
            f: {lvl: {k: v for k, v in describe_group([p for p in P if p[f] == lvl]).items() if k in ("n", "mean_improvement_per_job")}
                for lvl in sorted({r[f] for r in R})} for f in FACTORS},
        "improvement_by_selected_heuristic": {
            "label": "EXPLORATORY AND DESCRIPTIVE; not a success criterion and not used to select configurations",
            **{h: describe_group([p for p in P if p["best_heuristic"] == h]) for h in ("A", "B")}},
    }


def claim_summary(recs: list) -> dict | None:
    """Objective accounting of a run that recorded a claim rule; None for the original M2 run."""
    R = [r for r in recs if r.get("objective_claim") is not None]
    if not R:
        return None
    return {"claims": dict(Counter(r["objective_claim"] for r in R)), "n_with_record": len(R),
            **{s: {"discrepancies": {r["id"]: r["objective_discrepancy"] for r in R if r["set"] == s and r["objective_discrepancy"]},
                   "exceptions_accepted_as_verified": [r["id"] for r in R if r["set"] == s and r["exception_invoked"]],
                   "rejected_for_accounting": {r["id"]: r["accounting_problems"] for r in R if r["set"] == s and r["accounting_problems"]},
                   "per_job_checks_failed": [r["id"] for r in R if r["set"] == s and r["per_job_tardiness_agrees"] is False],
                   "unconstrained_exceptions": [r["id"] for r in R if r["set"] == s and r["unconstrained_exception_invoked"]],
                   "unconstrained_problems": {r["id"]: r["unconstrained_accounting_problems"] for r in R
                                              if r["set"] == s and r["unconstrained_accounting_problems"]}} for s in ("dev", "stress")}}


def analyze(ev: Path, inst_dir: Path, planned=None, gen_dir: Path | None = None, claim: str | None = None) -> tuple[dict, list]:
    keys = ("id", "size", "flexibility", "outage_level", "due_profile", "seed", "set")
    plan = [dict(zip(keys, p)) for p in (planned if planned is not None else dev_scenarios())]
    recs, phases, issues = account(plan, inst_dir, ev, gen_dir)
    if claim is not None:  # the rule the run was authorised to use
        for r in recs:
            if r["attempted"] and r.get("objective_claim") != claim:
                r["issues"].append(("objective_claim_not_as_authorised", f"recorded {r.get('objective_claim')}, expected {claim}"))
                if r["status"] == "evaluated_valid":
                    r.update(status="integrity_failure", status_reason="objective_claim_not_as_authorised", in_primary_statistics=False)
    for r in recs:
        issues += [{"id": r["id"], "code": c, "detail": t} for c, t in r.pop("issues")]
        r["integrity_issues"] = [x["code"] for x in issues if x.get("id") == r["id"]]
    done = all(p["state"] == "completed" for p in phases.values())
    settled = all(r["status"] in SETTLED for r in recs)
    checked = sum(r["status"] in ("evaluated_valid", "integrity_failure") for r in recs)
    failures = [r["id"] for r in recs if r["status"] != "evaluated_valid" or r["engineering_failure"]]
    started = any(p["state"] != "not_started" for p in phases.values())
    verdict = {
        "evidence_completeness": "complete" if done and settled and not issues else ("incomplete" if started else "none"),
        "validation_integrity": "fail" if issues else ("pass_for_checked_results" if checked else "not_assessed"),
        "n_results_checked": checked, "n_planned": len(recs),
        "execution": ("not_started" if not started else "incomplete" if not (done and settled)
                      else "completed_with_failures" if failures else "success"),
    }
    out = {"label": "DEVELOPMENT RESULTS - not held-out evidence; success criterion not evaluated here", "verdict": verdict,
           "integrity_issues": issues, "phases": {k: {x: p[x] for x in ("state", "reason")} for k, p in phases.items()},
           "gate_attempts": dict(sorted(Counter(p.stem.split("_", 3)[3] for p in ev.glob("dev_gate_*_*_*.json")).items()))}
    for name, role in (("dev", "primary development analysis"), ("stress", "descriptive only; never pooled with dev")):
        out[name] = summarise([r for r in recs if r["set"] == name], role)
    verdict["estimability"] = {s: out[s]["paired_improvement_per_job_vs_best_admissible_heuristic"]["estimability"]
                               for s in ("dev", "stress")}
    for k, p in phases.items():
        out[f"{k}_resources"] = p["resources"]
    accounting_out = claim_summary(recs)
    if accounting_out is not None:
        out["objective_accounting"] = accounting_out
    out["per_scenario"] = recs
    return out, recs


def exit_code(verdict: dict) -> int:
    if verdict["validation_integrity"] == "fail":
        return EXIT_INTEGRITY
    if verdict["execution"] in ("not_started", "incomplete") or verdict["evidence_completeness"] != "complete":
        return EXIT_INCOMPLETE
    return EXIT_WITH_FAILURES if verdict["execution"] == "completed_with_failures" else EXIT_OK


def write_outputs(out: dict, recs: list, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "dev_analysis.json").write_text(json.dumps(out, indent=2, allow_nan=False), encoding="utf-8")
    with open(dest / "dev_per_scenario.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_FIELDS, extrasaction="ignore", restval="")
        w.writeheader()
        for r in recs:
            w.writerow({k: ";".join(map(str, v)) if isinstance(v, list) else v for k, v in r.items()})
    if "objective_accounting" in out:
        with open(dest / "dev_objective_accounting.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=CLAIM_FIELDS, extrasaction="ignore", restval="")
            w.writeheader()
            w.writerows({k: ";".join(map(str, v)) if isinstance(v, list) else v for k, v in r.items()} for r in recs)


def main(argv=None, planned=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--evidence-dir", type=Path, default=ROOT / "evidence" / "m2")
    ap.add_argument("--instances-dir", type=Path, default=ROOT / "instances" / "dev")
    ap.add_argument("--generation-dir", type=Path, default=None,
                    help="supervision record of the generation phase, if the instances come from an earlier run")
    ap.add_argument("--out-dir", type=Path, default=None, help="default: the evidence directory")
    ap.add_argument("--objective-claim", choices=("raw_objective", "returned_variables"), default=None,
                    help="claim rule the run was authorised to use; every result must have recorded it")
    a = ap.parse_args(argv)
    out, recs = analyze(a.evidence_dir, a.instances_dir, planned, a.generation_dir, a.objective_claim)
    write_outputs(out, recs, a.out_dir or a.evidence_dir)
    print(json.dumps({k: v for k, v in out.items() if k != "per_scenario"}, indent=1))
    for r in recs:
        if r["status"] != "evaluated_valid":
            print(f"NOT IN STATISTICS {r['id']}: {r['status']} ({r['status_reason']})")
    v, code = out["verdict"], exit_code(out["verdict"])
    print(f"EVIDENCE {v['evidence_completeness']} | VALIDATION {v['validation_integrity']} "
          f"({v['n_results_checked']}/{v['n_planned']} planned scenarios checked) | EXECUTION {v['execution']} | exit {code}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
