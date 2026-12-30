"""Milestone 2 development worker (launched by run_dev.py under supervision).

  dev_worker.py generate <instances_dir>   -> one JSON per development/stress scenario
  dev_worker.py evaluate <instances_dir> <run_dir> -> per-scenario raw results + results.jsonl

Results are written as soon as each scenario finishes so partial evidence survives an abort.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from frs.accounting import expected_job_tardiness, reschedule_accounting  # noqa: E402
from frs.devplan import dev_scenarios  # noqa: E402
from frs.generator import make_scenario  # noqa: E402
from frs.model import Instance  # noqa: E402
from frs.outage import assemble, classify  # noqa: E402
from frs.pipeline import reschedule  # noqa: E402
from frs.policy import SOLVER_SEED, SOLVER_TIME_LIMIT_S, SOLVER_WORKERS  # noqa: E402
from frs.solver import solve_reschedule  # noqa: E402
from frs.validator import validate_revised  # noqa: E402


def generate(inst_dir: Path) -> int:
    inst_dir.mkdir(parents=True, exist_ok=False)
    log = inst_dir / "generation_log.jsonl"
    for name, s, f, o, d, seed, set_name in dev_scenarios():
        t0 = time.perf_counter()
        try:
            sc = make_scenario(s, f, o, seed, name, due_profile=d)
            sc["set"] = set_name
            (inst_dir / f"{name}.json").write_text(json.dumps(sc, indent=1))
            row = {"id": name, "ok": True, "orig_status": sc["original_solve"]["status"],
                   "orig_tardiness": sc["original_metrics"]["total_tardiness"],
                   "orig_makespan": sc["original_metrics"]["makespan"], "outage": sc["outage"]}
        except Exception as exc:  # recorded, never replaced (pre-registered)
            row = {"id": name, "ok": False, "error": repr(exc)}
        row["wall_s"] = round(time.perf_counter() - t0, 3)
        with log.open("a") as fh:
            fh.write(json.dumps(row) + "\n")
        print(json.dumps(row), flush=True)
    return 0


def _bmetrics(b):
    return {k: b.get(k) for k in ("valid", "admissible", "total_tardiness", "stability", "reassigned", "moved", "runtime_s")}


def evaluate(inst_dir: Path, run_dir: Path) -> int:
    (run_dir / "results").mkdir(parents=True, exist_ok=False)
    summary = run_dir / "results.jsonl"
    for name, *_ in dev_scenarios():
        f = inst_dir / f"{name}.json"
        if not f.exists():
            with summary.open("a") as fh:
                fh.write(json.dumps({"id": name, "missing_instance": True}) + "\n")
            continue
        sc = json.loads(f.read_text())
        inst = Instance.from_dict(sc["instance"])
        t0 = time.perf_counter()
        r = reschedule(inst, sc["original"], sc["outage"], time_limit=SOLVER_TIME_LIMIT_S, seed=SOLVER_SEED,
                       workers=SOLVER_WORKERS)
        wall = time.perf_counter() - t0
        # diagnostic only: unconstrained CP-SAT (no stability budget), never returned or used as comparator
        ctx = classify(inst, sc["original"], sc["outage"])
        hint = {e["op"]: (e["machine"], e["start"]) for e in r["repair"]["executions"] if e["status"] == "rescheduled"}
        un = solve_reschedule(ctx, None, time_limit=SOLVER_TIME_LIMIT_S, seed=SOLVER_SEED, workers=SOLVER_WORKERS, hint=hint)
        un_sched = assemble(ctx, un["assignment"]) if un["assignment"] is not None else None
        un_val = validate_revised(sc["instance"], sc["original"], sc["outage"], un_sched) if un_sched else None
        un_acc = reschedule_accounting(un, un_val["metrics"].get("total_tardiness") if un_val else None,
                                       schedule_feasible=un_val["valid"] if un_val else None,
                                       expected=expected_job_tardiness(sc["instance"], un_sched["executions"]) if un_sched else None,
                                       claim=r["objective_accounting"]["objective_claim"])
        acc = r["objective_accounting"]
        s, fv = r["solver"], r["final_validation"]
        row = {
            "id": name, "set": sc["set"], "seed": sc["seed"],
            **{k: sc["generator_config"][k] for k in ("size", "flexibility", "outage_level")},
            "due_profile": sc["due_profile"], "n_jobs": len(sc["instance"]["jobs"]),
            "n_ops": sum(len(j["ops"]) for j in sc["instance"]["jobs"]),
            "orig_status": sc["original_solve"]["status"], "orig_tardiness": sc["original_metrics"]["total_tardiness"],
            "n_reschedulable": len(r["reschedulable"]),
            "n_interrupted": r["repair_validation"]["metrics"]["interrupted"],
            "n_frozen": r["repair_validation"]["metrics"]["frozen"], "d_max": r["d_max"],
            "A": _bmetrics(r["baselines"]["A"]), "B": _bmetrics(r["baselines"]["B"]),
            "best_heuristic": r["best_heuristic"],
            "solver_status": s["status"], "solver_objective": s["objective"], "solver_best_bound": s["best_bound"],
            "solver_wall_s": round(s["solver_wall_time_s"], 4), "model_build_s": round(s["model_build_s"], 4),
            "candidate_valid": r["candidate_validation"]["valid"] if r["candidate_validation"] else None,
            "fallback_used": r["fallback_used"], "fallback_reason": r["fallback_reason"], "final_source": r["final_source"],
            "engineering_failure": r["engineering_failure"], "engineering_failure_reason": r["engineering_failure_reason"],
            "final_admissible": r["final_admissible"], "final_valid": fv["valid"],
            "final_total_tardiness": fv["metrics"]["total_tardiness"], "final_stability": fv["metrics"]["stability"],
            "final_reassigned": r["final_moves"]["reassigned"], "final_moved": r["final_moves"]["moved"],
            "unconstrained_status": un["status"], "unconstrained_objective": un["objective"],
            "unconstrained_best_bound": un["best_bound"],
            "unconstrained_valid": un_val["valid"] if un_val else None,
            "unconstrained_stability": un_val["metrics"]["stability"] if un_val else None,
            "tardiness_formulation": s["tardiness_formulation"],
            "candidate_recomputed_tardiness": acc["recomputed_total_tardiness"],
            "objective_discrepancy": acc["objective_discrepancy"], "objective_consistent": acc["consistent"],
            "unconstrained_recomputed_tardiness": un_acc["recomputed_total_tardiness"],
            "unconstrained_objective_discrepancy": un_acc["objective_discrepancy"],
            "objective_claim": acc["objective_claim"], "objective_discrepancy_cause": acc["discrepancy_cause"],
            "unconstrained_discrepancy_cause": un_acc["discrepancy_cause"],
            "diagnostic_engineering_failure": bool(un_acc["issues"]),
            "exception_invoked": acc["exception_invoked"], "accounting_issues": acc["issues"],
            "verified_objective": acc["verified_objective"], "unconstrained_exception_invoked": un_acc["exception_invoked"],
            "unconstrained_verified_objective": un_acc["verified_objective"],
            "end_to_end_s": round(r["end_to_end_s"], 4), "worker_wall_s": round(wall, 4),
        }
        full = {"scenario": sc, "result": r, "unconstrained_diagnostic": {"solver": {k: v for k, v in un.items() if k != "assignment"},
                                                                          "schedule": un_sched,
                                                                          "objective_accounting": un_acc}, "summary": row}
        (run_dir / "results" / f"{name}_result.json").write_text(json.dumps(full, indent=1, default=str))
        with summary.open("a") as fh:
            fh.write(json.dumps(row) + "\n")
        print(json.dumps({k: row[k] for k in ("id", "d_max", "solver_status", "final_total_tardiness", "final_source")}
                         | {"A_T": row["A"]["total_tardiness"], "B_T": row["B"]["total_tardiness"],
                            "B_adm": row["B"]["admissible"]}), flush=True)
    return 0


if __name__ == "__main__":
    mode = sys.argv[1]
    if mode == "generate":
        raise SystemExit(generate(Path(sys.argv[2])))
    if mode == "evaluate":
        raise SystemExit(evaluate(Path(sys.argv[2]), Path(sys.argv[3])))
    raise SystemExit(f"unknown mode {mode}")
