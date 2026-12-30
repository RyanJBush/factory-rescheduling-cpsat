"""Three-way comparison: original official run, retrospective replay, corrected execution (written before the latter exists).

For every scenario:  T_official - T_corrected = (T_official - T_replay) + (T_replay - T_corrected)
  accounting effect  = T_official - T_replay    saved candidates, no solving
  re-execution effect = T_replay - T_corrected  new model search PLUS wall-clock variability; may be negative
All scenarios, wins and regressions are listed. Nothing here selects a "best" run.

  python scripts/compare_m2c.py --replay <json> --corrected <dev_analysis.json> --out <json>
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

from replay_decisions import estimate  # noqa: E402

PASSED_THROUGH = (  # corrected run, straight from the independent analysis
    "best_heuristic", "solver_incumbent_objective", "objective_at_returned_variables", "recomputed_candidate_objective",
    "verified_objective", "objective_discrepancy", "exception_invoked", "accounting_problems", "solver_best_bound",
    "solver_relative_gap", "verified_relative_gap", "D_final", "D_max", "final_source", "fallback_reason",
    "engineering_failure_reason", "unconstrained_status", "unconstrained_verified_objective", "budget_cost", "solver_wall_s", "end_to_end_s")


def _concentration(gains: dict) -> dict:
    top = sorted(gains, key=gains.get, reverse=True)[:3]
    total = sum(gains.values())
    return {"top3": {i: round(gains[i], 6) for i in top}, "share_of_total": round(sum(gains[i] for i in top) / total, 4) if total else None}


def compare(replay: dict, corrected: dict) -> dict:
    new, rows = {r["id"]: r for r in corrected["per_scenario"]}, []
    if set(new) != {r["id"] for r in replay["per_scenario"]}:
        raise ValueError("the two runs do not cover the same scenarios")
    for o in replay["per_scenario"]:
        c, n = new[o["id"]], o["n_jobs"]
        row = {"id": o["id"], "set": o["set"], "corrected_status": c["status"], "T_best_heuristic": o["T_best_heuristic"],
               "T_official": o["original_T_final"], "T_replay": o["replay_T_final"], "T_corrected": None, "n_jobs": n}
        if c["status"] == "evaluated_valid":
            if (c["T_best_heuristic"], c["D_max"]) != (o["T_best_heuristic"], o["D_max"]):
                raise ValueError(f"{o['id']}: heuristics or budget changed; the runs are not comparable")
            t = c["T_final"]
            row.update(T_corrected=t, accounting_effect=o["original_T_final"] - o["replay_T_final"],
                       reexecution_effect=o["replay_T_final"] - t,
                       versus_official="win" if t < o["original_T_final"] else "tie" if t == o["original_T_final"] else "regression",
                       versus_replay="win" if t < o["replay_T_final"] else "tie" if t == o["replay_T_final"] else "regression",
                       solver_status_official=o["solver_status"], solver_status_corrected=c["solver_status"],
                       both_proven_optimal=o["solver_status"] == c["solver_status"] == "OPTIMAL",
                       improvement_per_job=(o["T_best_heuristic"] - t) / n)
            row.update({k: c.get(k) for k in PASSED_THROUGH})
            # both optima are of the same mathematical problem, so they must agree
            row["optimum_conflict"] = row["both_proven_optimal"] and o["raw_candidate_objective"] != c.get("verified_objective", c["solver_incumbent_objective"])
        rows.append(row)
    out = {"note": "development data; three separate result categories; not held-out evidence"}
    for s in ("dev", "stress"):
        R = [r for r in rows if r["set"] == s]
        ok = [r for r in R if r["T_corrected"] is not None]
        out[s] = {"n_planned": len(R), "n_comparable": len(ok), "not_comparable": [r["id"] for r in R if r["T_corrected"] is None],
                  "original_official": replay[s]["original_official"], "retrospective_replay": replay[s]["retrospective_replay"],
                  "corrected_execution": estimate([r["improvement_per_job"] for r in ok]) if ok else None,
                  **{f"{k}_{v}": [r["id"] for r in ok if r[k] == v] for k in ("versus_official", "versus_replay")
                     for v in ("win", "regression")},
                  "mean_effect_per_job": {k: round(sum(r[k] / r["n_jobs"] for r in ok) / len(ok), 6) if ok else None
                                          for k in ("accounting_effect", "reexecution_effect")},
                  "gain_concentration": {name: _concentration({r["id"]: g(r) for r in ok}) for name, g in (
                      ("original_official", lambda r: (r["T_best_heuristic"] - r["T_official"]) / r["n_jobs"]),
                      ("retrospective_replay", lambda r: (r["T_best_heuristic"] - r["T_replay"]) / r["n_jobs"]),
                      ("corrected_execution", lambda r: r["improvement_per_job"]))},
                  "solver_status": {k: dict(sorted(Counter(r[f"solver_status_{k}"] for r in ok).items())) for k in ("official", "corrected")},
                  "accepted_exceptions": [r["id"] for r in ok if r["exception_invoked"]],
                  "corrected_engineering_failures": {r["id"]: r["engineering_failure_reason"] for r in ok if r["engineering_failure_reason"]},
                  "optimum_conflicts": [r["id"] for r in ok if r["optimum_conflict"]]}
    out["per_scenario"] = rows
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for k in ("replay", "corrected", "out"):
        ap.add_argument(f"--{k}", type=Path, required=True)
    a = ap.parse_args(argv)
    if a.out.exists():
        print(f"STOP: {a.out} already exists")
        return 3
    out = compare(*(json.loads(p.read_text(encoding="utf-8")) for p in (a.replay, a.corrected)))
    a.out.write_text(json.dumps(out, indent=2, allow_nan=False), encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k != "per_scenario"}, indent=1))
    return 1 if out["dev"]["optimum_conflicts"] or out["stress"]["optimum_conflicts"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
