"""Supplementary descriptive analyses of the completed Milestone 2 development run (read-only on the evidence).

Requested by the reviewer after approving commit 05fe89a. They do NOT replace the pre-registered primary analysis
and do not alter any success criterion. No solver is called. Tardiness and stability are recomputed here directly
from the raw schedules, without using the analyzer's calculation, and compared with dev_analysis.json.

Writes evidence/m2/dev_supplementary.json.
"""
from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from frs.devstats import mean_ci  # noqa: E402
from frs.validator import validate_revised  # noqa: E402

EV = ROOT / "evidence" / "m2"


def tardiness(inst: dict, sched: dict) -> int:
    end = {e["op"]: e["end"] for e in sched["executions"]}
    return sum(max(0, end[j["ops"][-1]["id"]] - j["due"]) for j in inst["jobs"])


def spread(xs: list) -> dict:
    xs = sorted(xs)
    return {"n": len(xs), "min": round(xs[0], 4), "median": round(statistics.median(xs), 4),
            "mean": round(statistics.fmean(xs), 4), "max": round(xs[-1], 4)}


def estimate(rows: list, n_planned: int, key: str = "improvement") -> dict:
    xs = [r[key] for r in rows]
    return {**mean_ci(xs, n_planned), "median": round(statistics.median(xs), 6),
            "n_strict_improvement": sum(x > 0 for x in xs), "n_tie": sum(x == 0 for x in xs)}


def main() -> int:
    analysis = json.loads((EV / "dev_analysis.json").read_text(encoding="utf-8"))
    rows = []
    for rec in analysis["per_scenario"]:
        d = json.loads((EV / "dev_run" / "results" / f"{rec['id']}_result.json").read_text(encoding="utf-8"))
        sc, r = d["scenario"], d["result"]
        inst, n = sc["instance"], len(sc["instance"]["jobs"])
        th = tardiness(inst, r["baselines"][r["best_heuristic"]]["schedule"])
        tf = tardiness(inst, r["final"])
        row = {"id": rec["id"], "set": rec["set"], "h": r["best_heuristic"], "T_h": th, "T_final": tf,
               "improvement": (th - tf) / n, "engineering_failure_reason": r["engineering_failure_reason"],
               "B_invalid": not r["baselines"]["B"]["valid"], "B_admissible": r["baselines"]["B"]["admissible"],
               "agrees_with_analyzer": (th, tf) == (rec["T_best_heuristic"], rec["T_final"])
               and abs((th - tf) / n - rec["improvement_per_job_vs_best_heuristic"]) < 1e-12}
        cand = r["candidate"]
        row["claimed_minus_true_T"] = None if cand is None else r["solver"]["objective"] - tardiness(inst, cand)
        row["improvement_if_candidate_judged_on_true_T"] = row["improvement"]
        if cand is not None:
            v = validate_revised(inst, sc["original"], sc["outage"], cand, d_max=r["d_max"])  # no solver claim involved
            row["candidate_feasible_ignoring_claim"] = v["valid"]
            if v["valid"]:
                row["candidate_true_T"] = v["metrics"]["total_tardiness"]
                row["improvement_if_candidate_judged_on_true_T"] = max(0, th - row["candidate_true_T"]) / n
        rows.append(row)
    out = {"label": "SUPPLEMENTARY, DESCRIPTIVE, DEVELOPMENT DATA ONLY; the pre-registered primary analysis is in dev_analysis.json",
           "recomputation_agrees_with_analyzer": all(r["agrees_with_analyzer"] for r in rows)}
    for s in ("dev", "stress"):
        R = [r for r in rows if r["set"] == s]
        eng = [r["id"] for r in R if r["engineering_failure_reason"]]
        inv = [r["id"] for r in R if r["B_invalid"] and r["h"] == "A"]
        P = [r for r in analysis["per_scenario"] if r["set"] == s]
        out[s] = {
            "all_eligible_including_fallback": estimate(R, len(R)),
            "excluding_engineering_failures": {"excluded_ids": eng, **estimate([r for r in R if r["id"] not in eng], len(R))},
            "excluding_invalid_B_with_A_as_comparator": {"excluded_ids": inv, **estimate([r for r in R if r["id"] not in inv], len(R))},
            "POST_HOC_DIAGNOSTIC_candidates_judged_on_true_tardiness": {
                "warning": "not pre-registered and not requested; shows the size of the objective-slack defect; not a result",
                "changed_ids": [r["id"] for r in R if r["improvement_if_candidate_judged_on_true_T"] != r["improvement"]],
                **estimate(R, len(R), "improvement_if_candidate_judged_on_true_T")},
            "runtime_s": {k: spread([p[k] for p in P]) for k in ("solver_wall_s", "end_to_end_s", "A_runtime_s", "B_runtime_s", "orig_wall_s")},
            "budget_utilisation": spread([p["budget_utilisation"] for p in P]),
            "D_final_equals_D_max_ids": [p["id"] for p in P if p["D_final"] == p["D_max"]],
        }
    out["per_scenario"] = rows
    (EV / "dev_supplementary.json").write_text(json.dumps(out, indent=2, allow_nan=False), encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k != "per_scenario"}, indent=1))
    print([(r["id"], r["claimed_minus_true_T"]) for r in rows if r["claimed_minus_true_T"]])
    return 0 if out["recomputation_agrees_with_analyzer"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
