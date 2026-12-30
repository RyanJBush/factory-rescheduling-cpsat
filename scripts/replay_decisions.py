"""POST-HOC RETROSPECTIVE DECISION REPLAY of the original Milestone 2 development run.

NOT AN OFFICIAL RERUN. NOT HELD-OUT EVIDENCE. No optimizer is called or imported and nothing is regenerated: the
saved candidates of the original run are judged on their recomputed tardiness (frs.accounting.retrospective_decision).
The original evidence is only read, after its SHA-256 hashes are checked.

Writes evidence/m2c/retrospective_replay.json and .csv. Exit code: 0 ok, 1 evidence or check failure.
"""
from __future__ import annotations

import csv
import hashlib
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

from analyze_dev import own_metrics  # noqa: E402
from frs.accounting import original_accounting, reschedule_accounting, retrospective_decision  # noqa: E402
from frs.devplan import dev_scenarios  # noqa: E402
from frs.devstats import mean_ci  # noqa: E402
from frs.validator import validate_original, validate_revised  # noqa: E402

LABELS = ["POST-HOC RETROSPECTIVE DECISION REPLAY", "NOT AN OFFICIAL RERUN", "NOT HELD-OUT EVIDENCE"]
MANIFEST = ROOT / "evidence" / "m2c" / "original_evidence_sha256.json"


def evidence_mismatches(root: Path = ROOT, manifest: Path = MANIFEST) -> list:
    ref = json.loads(manifest.read_text(encoding="utf-8"))["sha256"]
    return [f for f, h in ref.items() if not (root / f).is_file() or hashlib.sha256((root / f).read_bytes()).hexdigest() != h]


def checked(sc: dict, sched: dict, d_max: int | None = None) -> dict:
    """Independent verdict: validator without solver claims, cross-checked with a second metric calculation."""
    v = validate_revised(sc["instance"], sc["original"], sc["outage"], sched)
    if not v["valid"]:
        return {"feasible": False, "errors": v["errors"], "T": None, "D": None, "within_budget": False}
    T, D = v["metrics"]["total_tardiness"], v["metrics"]["stability"]
    if (T, D) != own_metrics(sc["instance"], sc["original"], sc["outage"], sched)[:2]:
        raise ValueError("validator and own calculation disagree")
    return {"feasible": True, "errors": [], "T": T, "D": D, "within_budget": d_max is None or D <= d_max}


def replay_scenario(sc: dict, saved: dict) -> dict:
    r, n = saved["result"], len(sc["instance"]["jobs"])
    if saved["scenario"] != sc:
        raise ValueError("result was not produced from the saved scenario")
    if not validate_original(sc["instance"], sc["original"])["valid"]:
        raise ValueError("original schedule invalid")
    a = checked(sc, r["baselines"]["A"]["schedule"])
    b = checked(sc, r["baselines"]["B"]["schedule"], a["D"])
    h = "B" if b["feasible"] and b["within_budget"] and (b["T"], b["D"]) < (a["T"], a["D"]) else "A"
    th = (b if h == "B" else a)["T"]
    if (a["D"], h) != (r["d_max"], r["best_heuristic"]):
        raise ValueError("budget or best heuristic differs from the saved decision")
    final = checked(sc, r["final"], a["D"])
    if not (final["feasible"] and final["within_budget"]):
        raise ValueError("original final schedule is not admissible")
    raw = r["solver"]["objective"]
    c = checked(sc, r["candidate"], a["D"]) if r["candidate"] is not None else {"feasible": False, "within_budget": False, "T": None, "D": None}
    d = retrospective_decision(raw, feasible=c["feasible"], within_budget=c["within_budget"], tardiness=c["T"], heuristic_tardiness=th)
    t_new = c["T"] if d["accept"] else th
    un = saved["unconstrained_diagnostic"]
    u = checked(sc, un["schedule"]) if un["schedule"] is not None else {"T": None, "feasible": None}
    return {"id": sc["id"], "set": sc["set"], "n_jobs": n, "best_heuristic": h, "T_best_heuristic": th, "D_max": a["D"],
            "solver_status": r["solver"]["status"], "raw_candidate_objective": raw, "candidate_recomputed_tardiness": c["T"],
            "objective_discrepancy": None if raw is None or c["T"] is None else raw - c["T"],
            "candidate_stability": c["D"], "candidate_feasible": c["feasible"], "candidate_within_budget": c["within_budget"],
            "original_final_source": r["final_source"], "original_fallback_reason": r["fallback_reason"],
            "original_engineering_failure": r["engineering_failure_reason"], "original_T_final": final["T"],
            "original_improvement_per_job": (th - final["T"]) / n,
            "replay_decision": "accept_candidate" if d["accept"] else "keep_" + h, "replay_reason": d["reason"],
            "replay_T_final": t_new, "replay_improvement_per_job": (th - t_new) / n,
            "change_in_T_final": t_new - final["T"], "change_in_improvement_per_job": (final["T"] - t_new) / n,
            "unconstrained_accounting": reschedule_accounting(un["solver"], u["T"], schedule_feasible=u["feasible"]),
            "original_schedule_accounting": original_accounting(sc["instance"], sc["original"], sc["original_solve"], sc["tardiness_weight_K"])}


def estimate(xs: list) -> dict:
    return {**mean_ci(xs, len(xs)), "median": round(statistics.median(xs), 6), "n_improved": sum(x > 0 for x in xs),
            "n_tied": sum(x == 0 for x in xs), "improvement_frequency": round(sum(x > 0 for x in xs) / len(xs), 6)}


def main(out_dir: Path = ROOT / "evidence" / "m2c") -> int:
    bad = evidence_mismatches()
    if bad:
        print("STOP: original evidence differs from the reviewed archive:", bad)
        return 1
    rows = []
    for name, *_ in dev_scenarios():
        sc = json.loads((ROOT / "instances" / "dev" / f"{name}.json").read_text(encoding="utf-8"))
        saved = json.loads((ROOT / "evidence" / "m2" / "dev_run" / "results" / f"{name}_result.json").read_text(encoding="utf-8"))
        rows.append(replay_scenario(sc, saved))
    if "ortools" in sys.modules:
        raise RuntimeError("the replay must not load the optimizer")
    out = {"labels": LABELS, "optimizer_loaded": False, "original_evidence_hashes_verified": True}
    for s in ("dev", "stress"):
        R = [r for r in rows if r["set"] == s]
        out[s] = {"original_official": estimate([r["original_improvement_per_job"] for r in R]),
                  "retrospective_replay": estimate([r["replay_improvement_per_job"] for r in R]),
                  "changed_ids": [r["id"] for r in R if r["change_in_T_final"]]}
    out["objective_discrepancies"] = {
        "candidate": {r["id"]: r["objective_discrepancy"] for r in rows if r["objective_discrepancy"]},
        "unconstrained_diagnostic": {r["id"]: r["unconstrained_accounting"]["objective_discrepancy"] for r in rows
                                     if r["unconstrained_accounting"]["objective_discrepancy"]},
        "original_schedule": {r["id"]: r["original_schedule_accounting"] for r in rows
                              if not r["original_schedule_accounting"]["consistent"]}}
    out["per_scenario"] = rows
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "retrospective_replay.json").write_text(json.dumps(out, indent=2, allow_nan=False), encoding="utf-8", newline="\n")
    fields = ["label"] + [k for k, v in rows[0].items() if not isinstance(v, dict)]
    with open(out_dir / "retrospective_replay.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows({"label": "; ".join(LABELS), **r} for r in rows)
    print("\n".join(LABELS))
    print(json.dumps({k: v for k, v in out.items() if k not in ("per_scenario", "labels")}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
