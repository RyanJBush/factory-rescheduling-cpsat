"""Pilot worker: reschedules each saved pilot scenario sequentially (launched by run_pilot.py).

Each result is written as soon as it is produced so partial evidence survives an abort.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from frs.model import Instance  # noqa: E402
from frs.pipeline import reschedule  # noqa: E402
from frs.policy import SOLVER_SEED as SEED  # noqa: E402
from frs.policy import SOLVER_TIME_LIMIT_S as TIME_LIMIT_S  # noqa: E402
from frs.policy import SOLVER_WORKERS as WORKERS  # noqa: E402


def main():
    out = Path(sys.argv[1])  # run directory created (and checked to be new) by run_pilot.py
    (out / "results").mkdir(parents=True, exist_ok=False)
    summary_path = out / "results.jsonl"
    summary_path.write_text("")
    for f in sorted((ROOT / "instances" / "pilot").glob("pilot_*.json")):
        sc = json.loads(f.read_text())
        t0 = time.perf_counter()
        r = reschedule(Instance.from_dict(sc["instance"]), sc["original"], sc["outage"],
                       time_limit=TIME_LIMIT_S, seed=SEED, workers=WORKERS, heuristics=("A",))  # M1 semantics
        wall = time.perf_counter() - t0
        rv, fv, cv = r["repair_validation"], r["final_validation"], r["candidate_validation"]
        s = r["solver"]
        row = {
            "id": sc["id"], "seed": sc["seed"], **{k: sc["generator_config"][k] for k in ("size", "flexibility", "outage_level")},
            "n_jobs": len(sc["instance"]["jobs"]), "outage": sc["outage"],
            "orig_tardiness": sc["original_metrics"]["total_tardiness"], "orig_makespan": sc["original_metrics"]["makespan"],
            "n_reschedulable": len(r["reschedulable"]), "n_interrupted": rv["metrics"]["interrupted"],
            "n_frozen": rv["metrics"]["frozen"], "n_completed": rv["metrics"]["completed"],
            "repair_valid": rv["valid"], "repair_tardiness": rv["metrics"]["total_tardiness"], "d_max": r["d_max"],
            "solver_status": s["status"], "solver_objective": s["objective"], "solver_best_bound": s["best_bound"],
            "solver_wall_s": round(s["solver_wall_time_s"], 4), "solve_call_wall_s": round(s["solve_call_wall_s"], 4),
            "model_build_s": round(s["model_build_s"], 4), "horizon": s["horizon"],
            "candidate_valid": cv["valid"] if cv else None,
            "candidate_tardiness": cv["metrics"].get("total_tardiness") if cv else None,
            "candidate_stability": cv["metrics"].get("stability") if cv else None,
            "fallback_used": r["fallback_used"], "fallback_reason": r["fallback_reason"],
            "suspected_model_error": r["suspected_model_error"],
            "engineering_failure": r["engineering_failure"], "engineering_failure_reason": r["engineering_failure_reason"],
            "final_admissible": r["final_admissible"],
            "final_valid": fv["valid"], "final_total_tardiness": fv["metrics"]["total_tardiness"],
            "final_average_tardiness": round(fv["metrics"]["average_tardiness"], 4),
            "final_stability": fv["metrics"]["stability"], "final_makespan": fv["metrics"]["makespan"],
            "end_to_end_s": round(r["end_to_end_s"], 4), "worker_wall_s": round(wall, 4),
            "solver_params": s["params"],
        }
        full = {"scenario": sc, "result": r, "summary": row}
        (out / "results" / f"{sc['id']}_result.json").write_text(json.dumps(full, indent=1, default=str))
        with summary_path.open("a") as fh:
            fh.write(json.dumps(row) + "\n")
        print(json.dumps({k: row[k] for k in ("id", "solver_status", "repair_tardiness", "final_total_tardiness",
                                               "d_max", "final_stability", "fallback_reason", "end_to_end_s")}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
