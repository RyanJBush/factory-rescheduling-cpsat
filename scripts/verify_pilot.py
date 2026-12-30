"""Post-pilot verification of evidence/pilot/official_run (read-only on the run directory).

Two independent checks of every final schedule:
  1. frs.validator (self-contained; imports nothing from the pipeline), and
  2. a second minimal re-implementation in this file (feasibility, outage policy, tardiness, stability),
plus recomputation of displacement, paired improvements, budget utilisation, solver/fallback consistency,
reviewer-diagnostic agreement, instance identity and resource-threshold compliance.
Writes evidence/pilot/official_run_verification.json.
"""
from __future__ import annotations

import csv
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from frs import policy  # noqa: E402
from frs.validator import validate_revised  # noqa: E402

RUN = ROOT / "evidence" / "pilot" / "official_run"
REVIEWER = {"pilot_01": (50, 274), "pilot_02": (141, 500), "pilot_03": (0, 110), "pilot_04": (15, 124),
            "pilot_05": (102, 304), "pilot_06": (561, 1677), "pilot_07": (27, 323), "pilot_08": (183, 1386)}
GIB, MIB = policy.GIB, policy.MIB


def own_check(inst, original, outage, sched):
    """Minimal independent feasibility + metric recomputation. Returns (errors, metrics)."""
    errs = []
    fm, t_o, t_r = outage["machine"], outage["start"], outage["end"]
    dur = {o["id"]: o["durations"] for j in inst["jobs"] for o in j["ops"]}
    orig = {a["op"]: a for a in original["assignments"]}
    ex = {e["op"]: e for e in sched["executions"]}
    if set(ex) != set(dur) or len(ex) != len(sched["executions"]):
        errs.append("operation set mismatch")
    U = []
    for op, a in orig.items():
        e = ex.get(op)
        if e is None:
            continue
        if a["end"] <= t_o or (a["start"] < t_o and a["machine"] != fm):  # completed or frozen
            if (e["machine"], e["start"], e["end"]) != (a["machine"], a["start"], a["end"]):
                errs.append(f"{op} fixed op modified")
        else:
            U.append(op)
            if e["start"] < t_o:
                errs.append(f"{op} starts before outage")
        if e["machine"] not in dur[op] or e["end"] - e["start"] != dur[op][e["machine"]]:
            errs.append(f"{op} machine/duration invalid")
        if e["machine"] == fm and e["start"] < t_r and e["end"] > t_o:
            errs.append(f"{op} overlaps downtime")
    intervals = [(e["machine"], e["start"], e["end"]) for e in sched["executions"]]
    intervals += [(f["machine"], f["start"], f["end"]) for f in sched.get("fragments", [])]
    by_m = {}
    for m, s, e in intervals:
        by_m.setdefault(m, []).append((s, e))
    for m, iv in by_m.items():
        iv.sort()
        for (s1, e1), (s2, e2) in zip(iv, iv[1:]):
            if s2 < e1:
                errs.append(f"overlap on {m} at {s2}")
    tard = 0
    for j in inst["jobs"]:
        ops = [ex[o["id"]] for o in j["ops"] if o["id"] in ex]
        for a, b in zip(ops, ops[1:]):
            if b["start"] < a["end"]:
                errs.append(f"precedence {a['op']}->{b['op']}")
        tard += max(0, ops[-1]["end"] - j["due"]) if ops else 0
    interrupted = [op for op, a in orig.items() if a["start"] < t_o < a["end"] and a["machine"] == fm]
    frag = {f["op"]: (f["machine"], f["start"], f["end"]) for f in sched.get("fragments", [])}
    if set(frag) != set(interrupted) or any(frag[o] != (orig[o]["machine"], orig[o]["start"], t_o) for o in interrupted):
        errs.append("fragment records incorrect")
    shifts = {op: ex[op]["start"] - orig[op]["start"] for op in U}
    metrics = {"total_tardiness": tard, "stability": sum(abs(v) for v in shifts.values()), "n_reschedulable": len(U),
               "n_moved": sum(1 for v in shifts.values() if v != 0),
               "n_reassigned": sum(1 for op in U if ex[op]["machine"] != orig[op]["machine"]),
               "max_abs_shift": max((abs(v) for v in shifts.values()), default=0),
               "makespan": max(e["end"] for e in sched["executions"])}
    return errs, metrics


def main() -> int:
    ref_hashes = json.loads((ROOT / "evidence" / "pilot_instance_hashes.json").read_text())["sha256"]
    rows = [json.loads(line) for line in (RUN / "results.jsonl").read_text().splitlines() if line.strip()]
    sup = json.loads((RUN / "supervisor.json").read_text())
    per, issues = [], []
    files = sorted((RUN / "results").glob("pilot_*_result.json"))
    for f in files:
        d = json.loads(f.read_text())
        sc, r, summ = d["scenario"], d["result"], d["summary"]
        key = sc["id"][:8]
        inst_file = ROOT / "instances" / "pilot" / f"{sc['id']}.json"
        same_instance = (json.loads(inst_file.read_text()) == sc
                         and hashlib.sha256(inst_file.read_bytes()).hexdigest() == ref_hashes[inst_file.name])
        inst, orig, out = sc["instance"], sc["original"], sc["outage"]
        n_jobs = len(inst["jobs"])
        v_final = validate_revised(inst, orig, out, r["final"], d_max=r["d_max"])
        v_rep = validate_revised(inst, orig, out, r["repair"])
        e_final, m_final = own_check(inst, orig, out, r["final"])
        e_rep, m_rep = own_check(inst, orig, out, r["repair"])
        m_cand = own_check(inst, orig, out, r["candidate"])[1] if r["candidate"] else None
        s = r["solver"]
        cand_T = m_cand["total_tardiness"] if m_cand else None
        expected_fallback = not (r["candidate"] is not None and r["candidate_validation"]["valid"]
                                 and cand_T < m_rep["total_tardiness"])
        # the candidate can be identical to the repair (e.g. repair already optimal and used as hint): report that
        if r["candidate"] is not None and r["candidate"] == r["repair"] and r["final"] == r["repair"]:
            final_is = "repair (identical to candidate)"
        else:
            final_is = "candidate" if r["final"] == r["candidate"] else ("repair" if r["final"] == r["repair"] else "other")
        improvement = m_rep["total_tardiness"] - m_final["total_tardiness"]
        checks = {
            "instance_identical_to_saved": same_instance,
            "row_in_results_jsonl_matches": any(x == summ for x in rows),
            "final_valid_validator": v_final["valid"],
            "final_valid_own_check": not e_final,
            "repair_valid_validator": v_rep["valid"],
            "repair_valid_own_check": not e_rep,
            "final_within_budget": m_final["stability"] <= r["d_max"],
            "d_max_equals_repair_stability": r["d_max"] == m_rep["stability"],
            "metrics_agree_validator_own": (v_final["metrics"]["total_tardiness"], v_final["metrics"]["stability"])
                                           == (m_final["total_tardiness"], m_final["stability"]),
            "reported_final_metrics_match": (summ["final_total_tardiness"], summ["final_stability"])
                                            == (m_final["total_tardiness"], m_final["stability"]),
            "repair_matches_reviewer": (m_rep["total_tardiness"], r["d_max"]) == REVIEWER[key],
            "solver_params_as_policy": s["params"]["num_workers"] == policy.SOLVER_WORKERS
                                       and s["params"]["random_seed"] == policy.SOLVER_SEED
                                       and s["params"]["max_time_in_seconds"] == policy.SOLVER_TIME_LIMIT_S,
            "optimal_implies_objective_eq_bound": s["status"] != "OPTIMAL" or s["objective"] == s["best_bound"],
            "solver_objective_eq_recomputed_candidate": cand_T is None or s["objective"] == cand_T,
            "solver_stability_eq_recomputed_candidate": m_cand is None or s["solver_stability"] == m_cand["stability"],
            "fallback_classification_consistent": r["fallback_used"] == expected_fallback
                                                  and r["final"] == (r["repair"] if expected_fallback else r["candidate"]),
            "no_engineering_failure": not r["engineering_failure"] and not r["suspected_model_error"],
            "solver_wall_within_limit": s["solver_wall_time_s"] <= policy.SOLVER_TIME_LIMIT_S + 0.5,
        }
        for k, ok in checks.items():
            if not ok:
                issues.append(f"{key}: {k}")
        per.append({
            "id": sc["id"], "n_jobs": n_jobs, "n_reschedulable": m_final["n_reschedulable"],
            "original_tardiness": sc["original_metrics"]["total_tardiness"],
            "repair_tardiness": m_rep["total_tardiness"], "candidate_tardiness": cand_T,
            "final_tardiness": m_final["total_tardiness"],
            "absolute_improvement": improvement,
            "average_improvement_per_job": round(improvement / n_jobs, 4),
            "relative_improvement": round(improvement / m_rep["total_tardiness"], 4) if m_rep["total_tardiness"] else None,
            "d_max": r["d_max"], "final_stability": m_final["stability"],
            "budget_utilisation": round(m_final["stability"] / r["d_max"], 4) if r["d_max"] else None,
            "n_moved": m_final["n_moved"], "n_reassigned": m_final["n_reassigned"], "max_abs_shift": m_final["max_abs_shift"],
            "repair_makespan": m_rep["makespan"], "final_makespan": m_final["makespan"],
            "solver_status": s["status"], "objective": s["objective"], "best_bound": s["best_bound"],
            "fallback_used": r["fallback_used"], "fallback_reason": r["fallback_reason"],
            "engineering_failure": r["engineering_failure"], "final_is": final_is,
            "solver_wall_s": round(s["solver_wall_time_s"], 4), "end_to_end_s": round(r["end_to_end_s"], 4),
            "checks": checks, "own_check_errors": e_final,
        })

    # Resource compliance from the raw sample log.
    with open(RUN / "resource_samples.csv") as fh:
        samples = [(float(a), float(b), float(c)) for a, b, c in list(csv.reader(fh))[1:]]
    gaps = [b[0] - a[0] for a, b in zip(samples, samples[1:])]
    gate = json.loads((ROOT / "evidence" / "pilot" / "gate_check_09_passed.json").read_text())
    res = {
        "n_samples": len(samples), "first_sample_s": samples[0][0], "last_sample_s": samples[-1][0],
        "median_interval_s": round(sorted(gaps)[len(gaps) // 2], 4), "max_interval_s": round(max(gaps), 4),
        "peak_rss_mib": max(x[1] for x in samples), "min_available_gib": min(x[2] for x in samples),
        "benchmark_wall_s": sup["benchmark_wall_s"],
    }
    rchecks = {
        "gate_09_passed_raw_bytes": gate["passed"]
                                    and gate["measured"]["available_ram_bytes"] >= policy.ENTRY_MIN_AVAILABLE_GIB * GIB
                                    and gate["measured"]["free_disk_bytes"] >= policy.ENTRY_MIN_DISK_GIB * GIB,
        "gate_09_used_revision_2": gate["entry_min_available_gib"] == 3.0,
        "every_sample_rss_le_precautionary_512_mib": all(x[1] <= policy.PRECAUTION_MAX_RSS_MIB for x in samples),
        "every_sample_available_ge_precautionary_2_25_gib": all(x[2] >= policy.PRECAUTION_MIN_AVAILABLE_GIB for x in samples),
        "wall_le_supervisory_timeout": sup["benchmark_wall_s"] <= policy.SUPERVISORY_TIMEOUT_S,
        "no_abort": not sup["aborted"] and sup["worker_returncode"] == 0,
        "supervisor_peak_matches_samples": abs(sup["peak_worker_tree_rss_mib"] - res["peak_rss_mib"]) < 0.1,
        "supervisor_min_matches_samples": abs(sup["min_system_available_gib"] - res["min_available_gib"]) < 0.001,
        "all_eight_accounted": len(files) == 8 and len(rows) == 8 and sorted(x["id"] for x in rows) == [p["id"] for p in per],
        "sampling_median_le_100ms_plus_overhead": res["median_interval_s"] <= 0.125,
    }
    for k, ok in rchecks.items():
        if not ok:
            issues.append(f"resources: {k}")
    totals = {k: sum(p[k] for p in per) for k in ("repair_tardiness", "final_tardiness", "absolute_improvement")}
    out = {"run_dir": "evidence/pilot/official_run", "instances": per, "totals": totals,
           "n_improved": sum(p["absolute_improvement"] > 0 for p in per),
           "n_fallback": sum(p["fallback_used"] for p in per),
           "n_engineering_failures": sum(p["engineering_failure"] for p in per),
           "resources": res, "resource_checks": rchecks, "issues": issues, "all_checks_pass": not issues}
    (ROOT / "evidence" / "pilot" / "official_run_verification.json").write_text(json.dumps(out, indent=2))
    for p in per:
        print(f"{p['id'][:8]} {p['solver_status']:8} rep={p['repair_tardiness']:4} fin={p['final_tardiness']:3} "
              f"imp={p['absolute_improvement']:4} D={p['final_stability']:5}/{p['d_max']:<5} util={p['budget_utilisation']} "
              f"moved={p['n_moved']} reassigned={p['n_reassigned']} fb={p['fallback_reason']} checks_ok={all(p['checks'].values())}")
    print("totals", totals, "resources", res)
    print("ALL_CHECKS_PASS" if not issues else f"ISSUES: {issues}")
    return 0 if not issues else 1


if __name__ == "__main__":
    raise SystemExit(main())
