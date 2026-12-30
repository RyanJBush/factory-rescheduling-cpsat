"""Bounded synthetic check of the two tardiness formulations (M2C). Non-benchmark seeds only; not performance evidence.

  synthetic_tardiness_check.py reschedule <legacy_lower_bound|exact> <first_seed> <n> <out.json>
      tests.randcase, 16 jobs x 4 ops, 5 machines, due dates halved, 1 s limit, budget D_max = D(A), full pipeline
  synthetic_tardiness_check.py original   <legacy_lower_bound|exact> <first_seed> <n> <out.json>
      generator "large" instances (24 x 5, 8 machines), deterministic limit 0.5, lexicographic objective

Variants of "exact": exact+raw_objective (legacy claim rule; the default rule is returned_variables) and exact+keep_all (CP-SAT parameter
keep_all_feasible_solutions_in_presolve, an alternative that was only measured, never adopted).

A set with no FEASIBLE (early-stopped) incumbent says nothing about early-stopped incumbents; see n_feasible.
"""
from __future__ import annotations

import functools
import json
import sys
import time
from collections import Counter
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests"), str(ROOT / "scripts")]

from analyze_dev import own_incumbent_check  # noqa: E402
from randcase import random_case  # noqa: E402

from ortools.sat.python import cp_model  # noqa: E402

from frs.accounting import original_accounting  # noqa: E402
from frs.generator import generate_instance  # noqa: E402
from frs.model import Instance  # noqa: E402
from frs.pipeline import reschedule  # noqa: E402
from frs.solver import solve_original, solve_reschedule  # noqa: E402
from frs.validator import validate_original  # noqa: E402

RESERVED = [(20_261_211, 20_270_000), (300_000_000, 301_000_000), (700_000_000, 800_000_000), (900_000_001, 900_000_002)]


class KeepAllSolver(cp_model.CpSolver):
    def __init__(self):
        super().__init__()
        self.parameters.keep_all_feasible_solutions_in_presolve = True


def one_reschedule(seed: int, form: str) -> dict:
    inst, orig, out = random_case(seed, n_jobs=16, n_ops=4, n_machines=5, max_dur=20)
    for j in inst["jobs"]:
        j["due"] = max(1, j["due"] // 2)
    form, _, variant = form.partition("+")
    r = reschedule(Instance.from_dict(inst), orig, out, time_limit=1.0, solver=functools.partial(solve_reschedule, tardiness=form),
                   objective_claim="raw_objective" if variant == "raw_objective" or form != "exact" else None)
    a = r["objective_accounting"]
    own = own_incumbent_check(inst, r["candidate"], r["solver"], a["objective_claim"], a["schedule_feasible"])
    return {"seed": seed, "issues": a["issues"], "exception_invoked": a["exception_invoked"],
            "per_job_agrees": None if a["per_job_agreement"] is None else a["per_job_agreement"]["agrees"],
            "final_feasible": r["final_validation"]["valid"] and r["final_admissible"],
            "analyzer_agrees": bool(own["problems"]) == bool(a["issues"]) and own["exception"] == a["exception_invoked"], "status": a["solver_status"], "raw": a["raw_solver_objective"], "recomputed": a["recomputed_total_tardiness"],
            "discrepancy": a["objective_discrepancy"], "cause": a["discrepancy_cause"],
            "at_returned_variables": a["objective_at_returned_variables"], "schedule_feasible": a["schedule_feasible"], "best_bound": a["solver_best_bound"],
            "bound_ok": a["bound_not_above_recomputed"], "engineering_failure": r["engineering_failure_reason"],
            "T_final": r["final_validation"]["metrics"]["total_tardiness"], "final_source": r["final_source"]}


def one_original(seed: int, form: str) -> dict:
    inst, _ = generate_instance("large", "low" if seed % 2 else "high", seed, f"syn{seed}")
    o = solve_original(inst, time_limit=5.0, seed=12345, workers=1, deterministic_limit=0.5, tardiness=form.partition("+")[0])
    if o["assignments"] is None:
        return {"seed": seed, "status": o["status"], "discrepancy": None, "schedule_feasible": None}
    v = validate_original(inst.to_dict(), {"assignments": o["assignments"]})
    a = original_accounting(inst.to_dict(), {"assignments": o["assignments"]}, o, o["tardiness_weight_K"], schedule_feasible=v["valid"],
                            claim="returned_variables")
    return {"seed": seed, "issues": a["issues"], "exception_invoked": a["exception_invoked"],
            "per_job_agrees": a["per_job_agreement"]["agrees"], "status": o["status"], "raw": a["raw_weighted_objective"], "recomputed": a["reconstructed_weighted_objective"],
            "discrepancy": a["objective_discrepancy"], "cause": a["discrepancy_cause"],
            "at_returned_variables": a["objective_at_returned_variables"], "tardiness_slack": a["implied_tardiness_slack"],
            "actual_total_tardiness": a["actual_total_tardiness"], "schedule_feasible": v["valid"], "best_bound": o["best_bound"],
            "bound_ok": o["best_bound"] <= a["reconstructed_weighted_objective"]}


def main(stage: str, form: str, first: int, n: int, dest: Path) -> int:
    if any(lo <= s < hi for s in (first, first + n - 1) for lo, hi in RESERVED):
        raise SystemExit("seed range overlaps a benchmark partition")
    if form.endswith("+keep_all"):
        cp_model.CpSolver = KeepAllSolver
    t0, rows = time.perf_counter(), []
    for seed in range(first, first + n):
        rows.append((one_reschedule if stage == "reschedule" else one_original)(seed, form))
    st = Counter(r["status"] for r in rows)
    mem = psutil.Process().memory_info()
    out = {"label": "SYNTHETIC, NON-BENCHMARK; not performance evidence", "stage": stage, "formulation": form,
           "seeds": [first, first + n - 1], "n_attempted": len(rows), "n_feasible": st["FEASIBLE"], "n_optimal": st["OPTIMAL"],
           "other_statuses": {k: v for k, v in st.items() if k not in ("FEASIBLE", "OPTIMAL")},
           "n_over_reported": sum((r["discrepancy"] or 0) > 0 for r in rows),
           "n_under_reported": sum((r["discrepancy"] or 0) < 0 for r in rows),
           "over_reported_by_status": dict(Counter(r["status"] for r in rows if (r["discrepancy"] or 0) > 0)),
           "discrepancy_causes": dict(Counter(r["cause"] for r in rows if r.get("cause"))),
           "n_returned_variables_differ_from_schedule": sum(r.get("at_returned_variables") != r.get("recomputed") for r in rows),
           "n_infeasible_schedules": sum(r["schedule_feasible"] is False for r in rows),
           "n_bound_above_recomputed": sum(r.get("bound_ok") is False for r in rows),
           "n_engineering_failures": sum(r.get("engineering_failure") is not None for r in rows),
           "n_per_job_disagreements": sum(r.get("per_job_agrees") is False for r in rows),
           "n_exceptions_accepted": sum(r.get("exception_invoked") is True for r in rows),
           "n_with_accounting_issues": sum(bool(r.get("issues")) for r in rows),
           "n_final_schedule_not_feasible": sum(r.get("final_feasible") is False for r in rows),
           "n_pipeline_analyzer_disagreements": sum(r.get("analyzer_agrees") is False for r in rows),
           "wall_s": round(time.perf_counter() - t0, 1), "peak_rss_mib": round(getattr(mem, "peak_wset", mem.rss) / 2**20, 1),
           "examples": [r for r in rows if r["discrepancy"]][:5], "rows": rows}
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, indent=1), encoding="utf-8", newline="\n")
    print(json.dumps({k: v for k, v in out.items() if k not in ("rows", "examples")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), Path(sys.argv[5])))
