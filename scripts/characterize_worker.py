"""Characterization worker: full rescheduling pipeline on ONE scenario, from a cold interpreter.

Launched by characterize.py as a supervised subprocess, so Python start-up and imports are inside the
measured process. Writes result.json into the run directory given as argv[2].
"""
import time

T_START = time.perf_counter()

import json  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from frs.model import Instance  # noqa: E402
from frs.pipeline import reschedule  # noqa: E402  (imports OR-Tools / CP-SAT)

T_IMPORTED = time.perf_counter()


def main():
    scenario_path, run_dir = Path(sys.argv[1]), Path(sys.argv[2])
    sc = json.loads(scenario_path.read_text())
    t0 = time.perf_counter()
    r = reschedule(Instance.from_dict(sc["instance"]), sc["original"], sc["outage"], time_limit=2.0, seed=12345, workers=1)
    t1 = time.perf_counter()
    s = r["solver"]
    out = {
        "scenario_id": sc["id"],
        "timings_s": {"imports_after_interpreter_start": round(T_IMPORTED - T_START, 4),
                      "pipeline_end_to_end": round(r["end_to_end_s"], 4), "pipeline_call_wall": round(t1 - t0, 4),
                      "solver_wall": round(s["solver_wall_time_s"], 4), "model_build": round(s["model_build_s"], 4)},
        "solver": {k: s[k] for k in ("status", "objective", "best_bound", "num_branches", "num_conflicts", "params", "horizon", "d_max")},
        "n_reschedulable": len(r["reschedulable"]),
        "repair_tardiness": r["repair_validation"]["metrics"]["total_tardiness"],
        "candidate_valid": r["candidate_validation"]["valid"] if r["candidate_validation"] else None,
        "candidate_tardiness": (r["candidate_validation"] or {}).get("metrics", {}).get("total_tardiness"),
        "fallback_used": r["fallback_used"], "fallback_reason": r["fallback_reason"],
        "engineering_failure": r["engineering_failure"], "engineering_failure_reason": r["engineering_failure_reason"],
        "final_valid": r["final_validation"]["valid"], "final_admissible": r["final_admissible"],
        "final_metrics": r["final_validation"]["metrics"],
    }
    (run_dir / "result.json").write_text(json.dumps(out, indent=2))
    (run_dir / "full_result.json").write_text(json.dumps(r, indent=1, default=str))
    print(json.dumps(out["timings_s"]), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
