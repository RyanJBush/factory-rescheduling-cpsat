"""Analysis of the Milestone 3 held-out evaluation, exactly as pre-registered (docs/M3_HELD_OUT_EVALUATION_PLAN.md).

  analyze_heldout.py primary --out-dir <new directory>                 after finalize
  analyze_heldout.py primary --out-dir <new directory> --stopped       only for an experiment that stopped for review
  analyze_heldout.py repeat  --out-dir <new directory>                 timing repeat, never pooled with the primary

No optimizer is called. Outcomes of an experiment that is still running are never shown. Schedule checks are those of
analyze_dev.py; the statistics are in frs.heldout_stats.

Exit code: 0 complete and clean | 1 integrity problem | 3 not finished or incomplete | 4 complete with documented failures
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(Path(__file__).resolve().parent)]

import analyze_dev as base  # noqa: E402
import run_heldout  # noqa: E402

from frs import generator, heldout  # noqa: E402
from frs import heldout_stats as st  # noqa: E402

PLAN_KEYS = ("k", "configuration_index", "replicate_index", "batch", "id", *base.FACTORS, "seed", "set")
CLAIM = "returned_variables"
GAIN = "improvement_per_job_vs_best_heuristic"
CSV_FIELDS = ("k", "batch", "configuration_index", "replicate_index", *dict.fromkeys(
    base.CSV_FIELDS + base.CLAIM_FIELDS), "original_exception_invoked", "strict_policy_improvement_per_job")


# ---- additional checks for held-out scenarios ----------------------------------------------------------------
def check_original(plan: dict, sc: dict) -> list:
    """The instance follows from the seed, and the original schedule was built and accounted for by the corrected method."""
    bad = []

    def need(ok, code):
        if not ok:
            bad.append((code, ""))

    acc, s, inst = sc["original_objective_accounting"], sc["original_solve"], sc["instance"]
    need((sc["generator_version"], sc["tardiness_formulation"], sc["original_objective"]) == ("m2c", "exact", "lexicographic"),
         "original_not_built_by_corrected_generator")
    fresh, rng = generator.generate_instance(plan["size"], plan["flexibility"], plan["seed"], plan["id"], plan["due_profile"])
    need(json.loads(json.dumps(fresh.to_dict())) == inst, "instance_does_not_follow_from_seed")
    ends = {a["op"]: a["end"] for a in sc["original"]["assignments"]}
    cmax = max(ends.values())
    start = round(rng.uniform(0.2, 0.5) * cmax)
    busy = sorted({a["machine"] for a in sc["original"]["assignments"] if a["end"] > start}, key=lambda m: int(m[1:]))
    length = max(1, round({"short": 0.10, "long": 0.30}[plan["outage_level"]] * cmax))
    need(sc["outage"] == {"machine": rng.choice(busy), "start": start, "end": start + length}, "outage_does_not_follow_from_seed")
    need((s["seed"], s["workers"], s["deterministic_limit"], s["time_limit_s"])
         == (generator.ORIGINAL_SEED, 1, generator.ORIGINAL_DET_LIMIT, generator.ORIGINAL_TIME_LIMIT_S), "original_solver_parameters_differ")
    T = sum(max(0, ends[j["ops"][-1]["id"]] - j["due"]) for j in inst["jobs"])
    exact = sc["tardiness_weight_K"] * T + sum(ends.values())
    diff = s["objective"] - exact
    need((acc["objective_claim"], acc["issues"]) == (CLAIM, []), "original_accounting_policy_differs")
    need((acc["reconstructed_weighted_objective"], acc["verified_objective"], acc["raw_weighted_objective"], acc["objective_discrepancy"])
         == (exact, exact, s["objective"], diff), "original_accounting_differs_from_schedule")
    need(acc["per_job_agreement"] is not None and acc["per_job_agreement"]["agrees"] is True, "original_per_job_check_missing_or_failed")
    need(diff == 0 or (diff > 0 and s["status"] == "FEASIBLE"), "original_objective_inconsistent")
    need(acc["exception_invoked"] is (diff > 0), "original_exception_not_recorded")
    need(s["best_bound"] <= exact and (s["status"] != "OPTIMAL" or s["best_bound"] == exact), "original_bound_inconsistent")
    return bad


def strict_policy_gain(saved: dict, rec: dict) -> tuple[float, bool]:
    """Improvement if any difference between reported and recomputed objective rejected the saved candidate.
    Returns (improvement, newly rejected). Nothing is solved again."""
    r = saved["result"]
    if r["final_source"] != "cpsat":
        return rec[GAIN], False
    own = base.own_incumbent_check(saved["scenario"]["instance"], r["candidate"], r["solver"], "raw_objective", True)
    return (0.0, True) if own["problems"] else (rec[GAIN], False)


def collect(x, phase: str, batches) -> tuple[list, list, dict]:
    """Checked records of all planned scenarios, integrity issues and phase states."""
    recs, issues, phases = [], [], {}
    for b in batches:
        plan = [{k: r[k] for k in PLAN_KEYS} for r in heldout.batch_rows(x.manifest, b)]
        R, ph, extra = base.account(plan, x.instances(b), None, x.out("generate", b), x.out(phase, b))
        issues += [{"id": None, "batch": b, **i} for i in extra]
        phases[f"batch_{b}"] = ph
        for r in R:
            f = x.instances(b) / f"{r['id']}.json"
            if r["status"] in ("evaluated_valid", "integrity_failure"):
                sc = json.loads(f.read_text(encoding="utf-8"))
                try:
                    found = check_original(r, sc)
                    r["original_exception_invoked"] = sc["original_objective_accounting"]["exception_invoked"]
                except (KeyError, TypeError, ValueError, AttributeError) as exc:
                    found = [("original_record_malformed", repr(exc)[:120])]
                if r.get("objective_claim") != CLAIM:
                    found.append(("objective_claim_not_as_authorised", str(r.get("objective_claim"))))
                r["issues"] += found
                if found:
                    r.update(status="integrity_failure", in_primary_statistics=False,
                             status_reason="; ".join(filter(None, [r["status_reason"], *(c for c, _ in found)])))
            if r["status"] == "evaluated_valid":
                saved = json.loads((x.out(phase, b) / "results" / f"{r['id']}_result.json").read_text(encoding="utf-8"))
                r["strict_policy_improvement_per_job"], r["strict_policy_rejects"] = strict_policy_gain(saved, r)
                r["_candidate"] = saved["result"]["candidate"]
            issues += [{"id": r["id"], "batch": b, "code": c, "detail": t} for c, t in r.pop("issues")]
            r["integrity_issues"] = [i["code"] for i in issues if i["id"] == r["id"]]
        recs += R
    return sorted(recs, key=lambda r: r["k"]), issues, phases


# ---- statistics --------------------------------------------------------------------------------------------
def rows_of(recs: list) -> list:
    return [{"k": r["k"], "id": r["id"], "h": r["configuration_index"], "improvement": r[GAIN], "rec": r} for r in recs if r["in_primary_statistics"]]


def by_configuration(rows: list) -> dict:
    out = {}
    for r in rows:
        out.setdefault(r["h"], []).append(r["improvement"])
    return out


def estimates(rows: list, n_planned: int, n_conf: int) -> dict:
    return {"pooled": st.pooled_interval([r["improvement"] for r in rows], n_planned), "stratified": st.stratified_interval(by_configuration(rows), n_conf)}


def sensitivities(rows: list, n_planned: int, n_conf: int) -> dict:
    out = {"label": "SENSITIVITY ANALYSES; none replaces the primary result, whatever it shows"}
    groups = {"without_largest_gain": st.largest_gains(rows, 1), "without_three_largest_gains": st.largest_gains(rows, 3),
              "without_engineering_failures": [r for r in rows if r["rec"]["engineering_failure"]],
              "without_invalid_baseline_b": [r for r in rows if r["rec"]["T_B"] is None]}
    for name, gone in groups.items():
        ids = {r["id"] for r in gone}
        out[name] = {"n_excluded": len(gone), "excluded": [r["id"] for r in gone], "n": len(rows) - len(gone),
                     **estimates([r for r in rows if r["id"] not in ids], n_planned, n_conf)}
    changed = [r["id"] for r in rows if r["rec"]["strict_policy_rejects"]]
    out["strict_raw_objective_policy"] = {
        "n_excluded": 0, "excluded": [], "n": len(rows), "candidates_rejected_only_by_strict_policy": changed,
        **estimates([{**r, "improvement": r["rec"]["strict_policy_improvement_per_job"]} for r in rows], n_planned, n_conf)}
    return out


def descriptive(recs: list, rows: list) -> dict:
    P = [r["rec"] for r in rows]

    def tally(key, R=P):
        return dict(sorted(Counter(str(r.get(key)) for r in R).items()))

    def spread(key):
        v = [r[key] for r in P if r.get(key) is not None]
        return {"n": len(v), "median": statistics.median(v) if v else None, "max": max(v, default=None)}

    conf = {}
    for h in sorted({r["configuration_index"] for r in recs}):
        R = [r for r in recs if r["configuration_index"] == h]
        x = [r[GAIN] for r in R if r["in_primary_statistics"]]
        conf[h] = {**{f: R[0][f] for f in base.FACTORS}, "n_planned": len(R), "n_valid": len(x), "missing": [r["id"] for r in R if not r["in_primary_statistics"]],
                   **{k: v for k, v in st.describe(x).items() if k in ("mean", "median", "sd", "min", "max", "n_improved", "n_tied")}}
    return {"label": "DESCRIPTIVE", "improvement_per_job": st.describe([r["improvement"] for r in rows]),
            "largest_gains": [{"id": r["id"], "improvement": r["improvement"]} for r in st.largest_gains(rows, 3)],
            "by_configuration": conf,
            "by_factor": {f: {lv: {k: v for k, v in st.describe([r[GAIN] for r in P if r[f] == lv]).items() if k in ("n", "mean", "median", "n_improved", "n_tied")}
                              for lv in sorted({r[f] for r in recs})} for f in base.FACTORS},
            "zero_total_tardiness": {k: sum(r[k] == 0 for r in P) for k in ("T_A", "T_B", "T_best_heuristic", "T_final")},
            "best_heuristic": tally("best_heuristic"), "baseline_b_admissible": sum(r["B_admissible"] for r in P),
            "solver_status": tally("solver_status"), "unconstrained_status": tally("unconstrained_status"), "original_status": tally("orig_status"),
            "final_source": tally("final_source"), "fallback_reasons": tally("fallback_reason", [r for r in P if r["fallback_used"]]),
            "engineering_failures": {r["id"]: r["engineering_failure_reason"] for r in recs if r["engineering_failure"]},
            "accepted_exceptions": {"rescheduling": {r["id"]: r["objective_discrepancy"] for r in P if r["exception_invoked"]},
                                    "unconstrained_diagnostic": [r["id"] for r in P if r["unconstrained_exception_invoked"]],
                                    "original_schedule": [r["id"] for r in P if r["original_exception_invoked"]]},
            "relative_gap_unproven": {k: spread_of([r[k] for r in P if r["solver_status"] == "FEASIBLE" and r[k] is not None])
                                      for k in ("solver_relative_gap", "verified_relative_gap")},
            "runtime_s": {k: spread(k) for k in ("solver_wall_s", "end_to_end_s", "A_runtime_s", "B_runtime_s", "orig_wall_s")}}


def spread_of(v: list) -> dict:
    return {"n": len(v), "median": statistics.median(v) if v else None, "max": max(v, default=None)}


def resources(phases: dict) -> dict:
    keep = ("wall_s", "peak_worker_tree_rss_mib", "min_available_gib")
    steps = {f"{b}/{p}": {k: s["resources"][k] for k in keep} for b, ph in phases.items() for p, s in ph.items() if s["resources"]}
    return {"steps": steps, "total_wall_s": round(sum(s["wall_s"] for s in steps.values()), 2)}


def analyze_primary(x) -> tuple[dict, list]:
    tampering = x.verify_final() if (x.ev / "primary_sha256.json").is_file() else x.verify_completed()
    recs, issues, phases = collect(x, "evaluate", x.batches)
    n, m, rows = len(recs), x.manifest["n_configurations"], rows_of(recs)
    issues += [{"id": None, "batch": None, "code": "evidence_hash_mismatch", "detail": t} for t in tampering]
    material = [i for i in issues if not i["code"].startswith("diagnostic_")]
    executed = all(x.state(*s) == "completed" for s in x.steps) and (x.ev / "primary_sha256.json").is_file()
    settled = all(r["status"] in base.SETTLED for r in recs)
    primary = st.pooled_interval([r["improvement"] for r in rows], n)
    strat, boot = by_configuration(rows), x.manifest["bootstrap"]
    out = {"label": "MILESTONE 3 HELD-OUT RESULT" if x.official else "REHEARSAL ON SYNTHETIC SEEDS - NOT EVIDENCE",
           "assessment": {"1_execution": "completed" if executed else "not_completed",
                          "2_evidence": "integrity_problem" if material else "complete" if executed and settled else "incomplete",
                          "3_schedule_validity": {"planned": n, "valid_pairs": len(rows), "status_counts": dict(Counter(r["status"] for r in recs)),
                                                  "not_in_statistics": {r["id"]: f"{r['status']}: {r['status_reason']}" for r in recs if not r["in_primary_statistics"]},
                                                  "configurations_without_valid_pair": sorted(set(range(m)) - set(strat))},
                          "4_estimability": primary["estimability"],
                          "5_success_criterion": st.criterion(primary, evidence_ok=executed and not material)},
           "primary": primary,
           "supplementary": {"label": "SUPPLEMENTARY INTERVALS; not the success criterion", "stratified": st.stratified_interval(strat, m),
                             "bootstrap": st.bootstrap_interval(strat, m, draws=boot["draws"], seed=boot["seed"])},
           "sensitivity": sensitivities(rows, n, m), "descriptive": descriptive(recs, rows), "integrity_issues": issues,
           "gates": {f"{p}/{b}": [g.name for g in x.gates(p, b)] for p, b in x.steps}, "phases": {
               b: {p: {k: s[k] for k in ("state", "reason")} for p, s in ph.items()} for b, ph in phases.items()}, "resources": resources(phases)}
    code = 1 if material else 3 if not (executed and settled) else 4 if len(rows) < n or out["descriptive"]["engineering_failures"] else 0
    return {**out, "exit_code": code}, recs


# ---- timing repeat -------------------------------------------------------------------------------------------
def _placement(schedule: dict | None):
    return None if schedule is None else sorted((e["op"], e["machine"], e["start"], e["end"]) for e in schedule["executions"])


def analyze_repeat(x) -> tuple[dict, list]:
    b = x.manifest["timing_repeat"]["batch"]
    tampering = x.verify_final() + (x.verify_step("repeat", b) if x.state("repeat", b) == "completed" else ["the repeat is not completed"])
    first, i1, _ = collect(x, "evaluate", [b])
    second, i2, phases = collect(x, "repeat", [b])
    pairs, rows = [(p, q) for p, q in zip(first, second) if p["in_primary_statistics"] and q["in_primary_statistics"]], []
    for p, q in pairs:
        c1, c2 = _placement(p["_candidate"]), _placement(q["_candidate"])
        rows.append({"id": p["id"], "k": p["k"], "T_final_primary": p["T_final"], "T_final_repeat": q["T_final"],
                     "difference_T_final": q["T_final"] - p["T_final"], "difference_improvement_per_job": q[GAIN] - p[GAIN],
                     "status_primary": p["solver_status"], "status_repeat": q["solver_status"],
                     "accepted_primary": p["final_source"] == "cpsat", "accepted_repeat": q["final_source"] == "cpsat",
                     "discrepancy_primary": p["objective_discrepancy"], "discrepancy_repeat": q["objective_discrepancy"],
                     "end_to_end_s_primary": p["end_to_end_s"], "end_to_end_s_repeat": q["end_to_end_s"],
                     "difference_end_to_end_s": round(q["end_to_end_s"] - p["end_to_end_s"], 4),
                     "same_candidate_schedule": c1 == c2, "same_heuristics_and_budget": all(p[k] == q[k] for k in ("T_A", "T_B", "D_max", "best_heuristic"))})
    size = [abs(r["difference_improvement_per_job"]) for r in rows]
    n = len(rows)
    out = {"label": "TIMING VARIABILITY; SEPARATE FROM THE PRIMARY RESULT, NEVER POOLED" + ("" if x.official else " (REHEARSAL)"),
           "n_planned": len(first), "n_compared": n, "not_compared": [p["id"] for p, q in zip(first, second) if (p, q) not in pairs],
           "n_different_T_final": sum(r["difference_T_final"] != 0 for r in rows),
           "status_changes": [r["id"] for r in rows if r["status_primary"] != r["status_repeat"]],
           "acceptance_changes": [r["id"] for r in rows if r["accepted_primary"] != r["accepted_repeat"]],
           "discrepancy_changes": [r["id"] for r in rows if r["discrepancy_primary"] != r["discrepancy_repeat"]],
           "heuristic_changes_must_be_empty": [r["id"] for r in rows if not r["same_heuristics_and_budget"]],
           "share_identical_candidate_schedules": sum(r["same_candidate_schedule"] for r in rows) / n if n else None,
           "absolute_difference_improvement_per_job": {"median": statistics.median(size) if n else None, "max": max(size, default=None)},
           "absolute_difference_end_to_end_s": spread_of([abs(r["difference_end_to_end_s"]) for r in rows]),
           "integrity_issues": i1 + i2 + [{"code": "evidence_hash_mismatch", "detail": t} for t in tampering], "resources": resources(phases)}
    bad = [i for i in out["integrity_issues"] if not i["code"].startswith("diagnostic_")] or out["heuristic_changes_must_be_empty"]
    return {**out, "exit_code": 1 if bad else 0 if n == len(first) else 3}, rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("what", choices=("primary", "repeat"))
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--stopped", action="store_true", help="describe an experiment that stopped for review")
    ap.add_argument("--manifest", type=Path, default=run_heldout.MANIFEST)
    ap.add_argument("--workspace", type=Path)
    a = ap.parse_args(argv)
    try:
        x = run_heldout.Experiment(a.manifest, *((a.workspace / "m3", a.workspace / "m3_timing_repeat") if a.workspace else (run_heldout.EV, run_heldout.REPEAT_EV)))
        return run(x, a.what, a.out_dir, stopped=a.stopped)
    except run_heldout.Refused as exc:
        print("REFUSED:", exc)
        return exc.code


def run(x, what: str, out_dir: Path, *, stopped: bool = False) -> int:
    final = (x.ev / "primary_sha256.json").is_file()
    halted = x.next_step()[1].startswith("STOPPED")
    if what == "primary" and not final and not (stopped and halted):
        print("REFUSED: the primary experiment is not finalized; outcomes are not shown while it is running")
        return 3
    if what == "repeat" and not (final and x.state("repeat", 0) == "completed"):
        print("REFUSED: the timing repeat is not completed")
        return 3
    if out_dir.exists() or any(out_dir.resolve().is_relative_to(d.resolve()) for d in (x.ev, x.repeat_ev)):
        print("REFUSED: give a new output directory outside the evidence directories")
        return 3
    out, rows = analyze_primary(x) if what == "primary" else analyze_repeat(x)
    out_dir.mkdir(parents=True)
    if what == "primary":
        out["per_scenario"] = rows = [{k: v for k, v in r.items() if not k.startswith("_")} for r in rows]
    (out_dir / f"heldout_{what}.json").write_text(json.dumps(out, indent=1, allow_nan=False) + "\n", encoding="utf-8", newline="\n")
    fields = CSV_FIELDS if what == "primary" else list(rows[0]) if rows else ["id"]
    with open(out_dir / f"heldout_{what}.csv", "x", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore", restval="")
        w.writeheader()
        w.writerows({k: ";".join(map(str, v)) if isinstance(v, list) else v for k, v in r.items()} for r in rows)
    print(json.dumps({k: out[k] for k in (("label", "assessment", "primary", "exit_code") if what == "primary" else [k for k in out if k != "resources"])}, indent=1))
    return out["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
