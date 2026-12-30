"""Independent recalculation of the Milestone 3 result from the saved raw schedules (Milestone 3B, section 11).

Standard library only: nothing from frs, analyze_dev or analyze_heldout is imported, no solver is loaded. The rules are
written again from the protocol and docs/FORMULATION.md. The only exception is --heuristics, which reruns the two frozen,
deterministic heuristics and compares them with the saved baselines.

  independent_check.py <evidence dir> <repeat dir> <manifest> <analysis dir> <repeat analysis dir> <output json> [--heuristics]
Exit code 0: everything agrees. 1: at least one inconsistency (listed).
"""
import hashlib
import json
import math
import random
import statistics
import sys
from collections import Counter
from pathlib import Path

SIZES = {"small": (8, 3, 4), "medium": (16, 4, 6)}
FLEX, DUE = {"low": (1, 2), "high": (2, 4)}, {"standard": (0.4, 1.0), "tight": (0.1, 0.5)}
CONFIGS = [(s, f, o, d) for s in ("small", "medium") for f in ("low", "high") for o in ("short", "long") for d in ("standard", "tight")]
bad = []


def need(ok, where, what):
    if not ok:
        bad.append(f"{where}: {what}")
    return ok


def load(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def from_seed(size, flex, due, seed):
    """Machines, jobs and the random stream, rebuilt from the documented generator rules."""
    n, k, m = SIZES[size]
    rng, names = random.Random(seed), [f"M{i}" for i in range(1, m + 1)]
    jobs, work = [], []
    for j in range(1, n + 1):
        ops = []
        for o in range(1, k + 1):
            count = min(rng.randint(*FLEX[flex]), m)
            chosen = sorted(rng.sample(names, count), key=lambda x: int(x[1:]))
            p = rng.randint(5, 30)
            ops.append({"id": f"J{j}.{o}", "durations": {x: min(30, max(5, round(p * rng.uniform(0.8, 1.2)))) for x in chosen}})
        jobs.append({"id": f"J{j}", "ops": ops})
        work.append(sum(sum(o["durations"].values()) / len(o["durations"]) for o in ops))
    for job, w in zip(jobs, work):
        job["due"] = math.ceil(w + rng.uniform(*DUE[due]) * sum(work) / m)
    return names, jobs, rng


def feasible(jobs, rows, extra=()):
    """Every operation once, eligible, right length, job order kept, no machine used twice at a time."""
    at = {r["op"]: r for r in rows}
    ops = {o["id"]: o["durations"] for j in jobs for o in j["ops"]}
    if len(at) != len(rows) or set(at) != set(ops):
        return False
    if any(r["machine"] not in ops[r["op"]] or r["start"] < 0 or r["end"] - r["start"] != ops[r["op"]][r["machine"]] for r in rows):
        return False
    if any(at[a["id"]]["end"] > at[b["id"]]["start"] for j in jobs for a, b in zip(j["ops"], j["ops"][1:])):
        return False
    use = sorted([(r["machine"], r["start"], r["end"]) for r in rows] + list(extra))
    return all(a[0] != b[0] or a[2] <= b[1] for a, b in zip(use, use[1:]))


def tardiness(jobs, rows):
    end = {r["op"]: r["end"] for r in rows}
    return {j["id"]: max(0, end[j["ops"][-1]["id"]] - j["due"]) for j in jobs}


def revised(jobs, original, outage, sched):
    """(feasible, total tardiness, displacement, tardiness per job) of a schedule after the outage."""
    if sched is None:
        return False, None, None, None
    old = {r["op"]: r for r in original}
    t, r, m = outage["start"], outage["end"], outage["machine"]
    lost = {(o, a["machine"], a["start"], t) for o, a in old.items() if a["machine"] == m and a["start"] < t < a["end"]}
    movable = {o for o, a in old.items() if a["start"] >= t} | {x[0] for x in lost}
    rows = sched["executions"]
    if not feasible(jobs, rows, [x[1:] for x in lost] + [(m, t, r)]):
        return False, None, None, None
    new = {x["op"]: x for x in rows}
    ok = all((new[o]["start"] >= t) if o in movable else all(new[o][k] == old[o][k] for k in ("machine", "start", "end")) for o in old)
    ok = ok and {(f["op"], f["machine"], f["start"], f["end"]) for f in sched["fragments"]} == lost and len(sched["fragments"]) == len(lost)
    per = tardiness(jobs, rows)
    return ok, sum(per.values()), sum(abs(new[o]["start"] - old[o]["start"]) for o in movable), per


def incumbent(s, T, per):
    """(accepted, exception used) for a feasible schedule under the returned_variables rule."""
    obj, bound = s["raw_objective_value"], s["raw_best_bound"]
    ok = s["status"] in ("OPTIMAL", "FEASIBLE") and s["tardiness_formulation"] == "exact" and s["solver_job_tardiness"] == per
    ok = ok and abs(obj - s["objective"]) < 1e-3 and round(bound) == s["best_bound"] and bound <= T + 1e-3 and obj >= T - 1e-3
    if s["status"] == "OPTIMAL":
        ok = ok and abs(obj - T) < 1e-3 and abs(bound - T) < 1e-3
    return ok, ok and obj > T + 1e-3


def check(plan, folder, run, w):
    """All values of one scenario, recalculated."""
    f = folder / "instances" / f"{plan['id']}.json"
    if not f.is_file():
        return None
    sc, d = load(f), load(run / "results" / f"{plan['id']}_result.json")
    r, inst = d["result"], sc["instance"]
    need(d["scenario"] == sc, w, "result belongs to another scenario")
    k = plan["k"]
    size, flex, out, due = CONFIGS[k % 16]
    need((sc["seed"], plan["seed"]) == (plan["base"] + 1000 * k,) * 2 and sc["id"] == plan["id"], w, "seed or ID")
    cfg = sc["generator_config"]
    need((cfg["size"], cfg["flexibility"], cfg["outage_level"], sc["due_profile"]) == (size, flex, out, due), w, "configuration")
    names, jobs, rng = from_seed(size, flex, due, sc["seed"])
    need(inst["machines"] == names and [{x: j[x] for x in ("id", "due", "ops")} for j in inst["jobs"]] == [{x: j[x] for x in ("id", "due", "ops")} for j in jobs], w, "instance differs from its seed")
    orig = sc["original"]["assignments"]
    need(feasible(jobs, orig), w, "original schedule infeasible")
    cmax = max(a["end"] for a in orig)
    t = round(rng.uniform(0.2, 0.5) * cmax)
    m = rng.choice(sorted({a["machine"] for a in orig if a["end"] > t}, key=lambda x: int(x[1:])))
    need(sc["outage"] == {"machine": m, "start": t, "end": t + max(1, round((0.1 if out == "short" else 0.3) * cmax))}, w, "outage")
    s0, acc = sc["original_solve"], sc["original_objective_accounting"]
    exact = sc["tardiness_weight_K"] * sum(tardiness(jobs, orig).values()) + sum(a["end"] for a in orig)
    over = s0["objective"] - exact
    need(sc["tardiness_formulation"] == "exact" and acc["objective_claim"] == "returned_variables" and acc["issues"] == [], w, "original method")
    need(acc["verified_objective"] == exact and s0["best_bound"] <= exact and (over == 0 or (over > 0 and s0["status"] == "FEASIBLE")) and acc["exception_invoked"] == (over > 0), w, "original objective")

    v = {n: revised(jobs, orig, sc["outage"], r["baselines"][n]["schedule"]) for n in "AB"}
    if not need(v["A"][0], w, "baseline A infeasible"):
        return None
    dmax = v["A"][2]
    b_ok = v["B"][0] and v["B"][2] <= dmax
    h = "B" if b_ok and v["B"][1:3] < v["A"][1:3] else "A"
    need((r["d_max"], r["best_heuristic"], r["baselines"]["B"]["admissible"]) == (dmax, h, b_ok), w, "budget, heuristic or admissibility")
    s, th = r["solver"], v[h][1]
    p = s["params"]
    need((p["num_workers"], p["random_seed"], p["max_time_in_seconds"]) == (1, 12345, 2.0), w, "solver settings")
    c = revised(jobs, orig, sc["outage"], r["candidate"])
    accepted, exc, strict = False, False, False
    if r["candidate"] is not None:
        fine, exc = incumbent(s, c[1], c[3]) if c[0] else (False, False)
        accepted = fine and c[2] <= dmax and s["solver_stability"] == c[2] and c[1] < th
        strict = accepted and not exc
    fin = revised(jobs, orig, sc["outage"], r["final"])
    need(fin[0] and fin[2] <= dmax, w, "final schedule infeasible or over budget")
    need(r["final"] == (r["candidate"] if accepted else r["baselines"][h]["schedule"]), w, "final is not the schedule the rules select")
    need(r["final_source"] == ("cpsat" if accepted else h) and r["fallback_used"] == (not accepted), w, "recorded source")
    need(r["objective_accounting"]["exception_invoked"] == exc, w, "recorded exception")
    engineering = not v["B"][0] or s["status"] in ("INFEASIBLE", "MODEL_INVALID") or (r["candidate"] is not None and not (c[0] and c[2] <= dmax and incumbent(s, c[1], c[3])[0]))
    need(r["engineering_failure"] == engineering, w, "engineering failure flag")
    un = d["unconstrained_diagnostic"]
    u = revised(jobs, orig, sc["outage"], un["schedule"])
    u_ok = un["schedule"] is None or (u[0] and incumbent(un["solver"], u[1], u[3])[0])
    n = len(jobs)
    return {"k": k, "h": k % 16, "gain": (th - fin[1]) / n, "strict_gain": (th - fin[1]) / n if strict or not accepted else 0.0, "T_A": v["A"][1], "T_B": v["B"][1],
            "T_h": th, "T_final": fin[1], "best": h, "B_admissible": b_ok, "status": s["status"], "exception": exc, "discrepancy": None if s["objective"] is None else s["objective"] - c[1],
            "engineering": engineering, "accepted": accepted, "diagnostic_ok": u_ok, "original_exception": over > 0,
            "candidate": None if r["candidate"] is None else sorted((x["op"], x["machine"], x["start"]) for x in r["candidate"]["executions"]),
            "final": sorted((x["op"], x["machine"], x["start"]) for x in r["final"]["executions"])}


def t_quantile(df, tail=0.025):
    """Upper quantile by Simpson integration of the density (x = sqrt(df) tan u) and bisection."""
    def area(a, b, n=2000):
        g = [math.cos(a + i * (b - a) / n) ** (df - 1) for i in range(n + 1)]
        return (b - a) / n / 3 * (g[0] + g[-1] + 4 * sum(g[1:-1:2]) + 2 * sum(g[2:-1:2]))
    half, lo, hi = area(0, math.pi / 2), 0.0, math.pi / 2
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if area(mid, math.pi / 2) / half / 2 > tail else (lo, mid)
    return math.sqrt(df) * math.tan(lo)


def interval(x):
    m, half = statistics.fmean(x), t_quantile(len(x) - 1) * statistics.stdev(x) / math.sqrt(len(x))
    return [m, m - half, m + half]


def stratified(x, h):
    g = {c: [a for a, b in zip(x, h) if b == c] for c in range(16)}
    if any(len(v) < 2 for v in g.values()):
        return None
    q = [statistics.variance(v) / len(v) / 256 for v in g.values()]
    df = sum(q) ** 2 / sum(a * a / (len(v) - 1) for a, v in zip(q, g.values()))
    m = statistics.fmean(statistics.fmean(v) for v in g.values())
    return [m, m - t_quantile(df) * math.sqrt(sum(q)), m + t_quantile(df) * math.sqrt(sum(q))]


def bootstrap(x, h, draws=20_000):
    """Same method in plain Python with another random generator: agreement only up to simulation error."""
    g, rng = [[a for a, b in zip(x, h) if b == c] for c in range(16)], random.Random(1)
    if not all(g):
        return None
    means = sorted(sum(sum(rng.choices(v, k=len(v))) / len(v) for v in g) / 16 for _ in range(draws))
    return [statistics.fmean(x), means[int(0.025 * draws)], means[int(0.975 * draws) - 1]]


def close(a, b, tol=1e-6):
    return a is not None and b is not None and len(a) == len(b) and all(abs(x - y) <= tol for x, y in zip(a, b))


def rerun_heuristics(folder, run, plan):
    sys.path.insert(0, str(Path.cwd() / "src"))
    from frs.dispatch import edd_dispatch
    from frs.model import Instance
    from frs.outage import classify
    from frs.repair import right_shift
    d = load(run / "results" / f"{plan['id']}_result.json")
    ctx = classify(Instance.from_dict(d["scenario"]["instance"]), d["scenario"]["original"], d["scenario"]["outage"])
    return all(json.loads(json.dumps(f(ctx))) == d["result"]["baselines"][n]["schedule"] for n, f in (("A", right_shift), ("B", edd_dispatch)))


def main(ev, rep, manifest, analysis, rep_analysis, out, *flags):
    ev, rep, man = Path(ev), Path(rep), load(manifest)
    final = load(ev / "primary_sha256.json")["sha256"]
    here = {p.relative_to(ev).as_posix(): sha(p) for p in ev.rglob("*") if p.is_file() and p.name != "primary_sha256.json"}
    need(here == final, "primary evidence", "hashes or file list differ")
    done = load(rep / "evaluation" / "complete.json")
    here2 = {p.relative_to(rep).as_posix(): sha(p) for p in rep.rglob("*") if p.is_file() and p.name != "complete.json"}
    need(here2 == done["sha256"] and done["previous_record_sha256"] == sha(ev / "primary_sha256.json"), "repeat evidence", "hashes, file list or link to the primary differ")
    base = man["scenarios"][0]["seed"]
    plans = [{**s, "base": base} for s in man["scenarios"]]
    need([p["k"] for p in plans] == list(range(len(plans))) and len({p["id"] for p in plans}) == len(plans), "manifest", "k or IDs")
    rows, missing = [], []
    for p in plans:
        folder = ev / f"batch_{p['k'] // 16}"
        r = check(p, folder, folder / "evaluation", p["id"])
        if r is None:
            missing.append(p["id"])
        else:
            rows.append({"id": p["id"], **r})
    if "--heuristics" in flags:
        for p in plans:
            folder = ev / f"batch_{p['k'] // 16}"
            if p["id"] not in missing:
                need(rerun_heuristics(folder, folder / "evaluation", p), p["id"], "a saved baseline differs from the rerun heuristic")
    x, h = [r["gain"] for r in rows], [r["h"] for r in rows]
    a = load(Path(analysis) / "heldout_primary.json")
    theirs = {r["id"]: r for r in a["per_scenario"] if r["in_primary_statistics"]}
    need(set(theirs) == {r["id"] for r in rows}, "analyzer", "set of valid pairs differs")
    for r in rows:
        t = theirs.get(r["id"])
        if t:
            pairs = {"gain": "improvement_per_job_vs_best_heuristic", "strict_gain": "strict_policy_improvement_per_job", "T_A": "T_A", "T_B": "T_B", "T_h": "T_best_heuristic", "T_final": "T_final",
                     "best": "best_heuristic", "B_admissible": "B_admissible", "status": "solver_status", "exception": "exception_invoked", "discrepancy": "objective_discrepancy", "engineering": "engineering_failure",
                     "original_exception": "original_exception_invoked"}
            for mine, name in pairs.items():
                need(r[mine] == t[name], r["id"], f"analyzer reports another {name}")
    order = sorted(rows, key=lambda r: (-r["gain"], r["k"]))
    sets = {"without_largest_gain": order[1:], "without_three_largest_gains": order[3:], "without_engineering_failures": [r for r in rows if not r["engineering"]],
            "without_invalid_baseline_b": [r for r in rows if r["T_B"] is not None]}
    mine = {"pooled": interval(x), "stratified": stratified(x, h), "bootstrap_other_generator": bootstrap(x, h), "strict_raw_objective_policy": interval([r["strict_gain"] for r in rows]),
            **{n: interval([r["gain"] for r in v]) for n, v in sets.items()}}
    need(close(mine["pooled"], [a["primary"]["mean"], *a["primary"]["ci95"]]), "analyzer", "primary interval differs")
    st = a["supplementary"]["stratified"]
    need((mine["stratified"] is None and st["ci95"] is None) or close(mine["stratified"], [st["mean"], *(st["ci95"] or [])], 1e-5), "analyzer", "stratified interval differs")
    bs = a["supplementary"]["bootstrap"]
    need((mine["bootstrap_other_generator"] is None and bs["ci95"] is None) or close(mine["bootstrap_other_generator"], [bs["mean"], *(bs["ci95"] or [])], 0.1), "analyzer", "bootstrap interval differs by more than 0.1")
    for n in (*sets, "strict_raw_objective_policy"):
        need(close(mine[n], [a["sensitivity"][n]["pooled"]["mean"], *a["sensitivity"][n]["pooled"]["ci95"]]), "analyzer", f"{n} differs")
    verdict = "indeterminate_pending_review" if missing or bad else "met" if mine["pooled"][0] >= 1 and mine["pooled"][1] > 0 else "not_met"
    need(verdict == a["assessment"]["5_success_criterion"]["verdict"], "analyzer", "verdict differs")

    second = [{"id": p["id"], **r} for p in plans[:16] if (r := check(p, ev / "batch_0", rep / "evaluation", "repeat " + p["id"]))]
    first = {r["id"]: r for r in rows}
    both = [(first[r["id"]], r) for r in second if r["id"] in first]
    diff = [abs(q["gain"] - p["gain"]) for p, q in both]
    b = load(Path(rep_analysis) / "heldout_repeat.json")
    timing = {"n": len(both), "identical_candidates": sum(p["candidate"] == q["candidate"] for p, q in both), "identical_final_schedules": sum(p["final"] == q["final"] for p, q in both),
              "mean_absolute_difference": statistics.fmean(diff), "median_absolute_difference": statistics.median(diff), "max_absolute_difference": max(diff),
              "T_final_differences": {p["id"]: q["T_final"] - p["T_final"] for p, q in both if p["T_final"] != q["T_final"]},
              "status_changes": [p["id"] for p, q in both if p["status"] != q["status"]], "selection_changes": [p["id"] for p, q in both if p["accepted"] != q["accepted"]],
              "exception_changes": [p["id"] for p, q in both if p["exception"] != q["exception"]], "heuristic_changes": [p["id"] for p, q in both if (p["T_A"], p["T_B"], p["best"]) != (q["T_A"], q["T_B"], q["best"])]}
    need((b["n_compared"], b["absolute_difference_improvement_per_job"]["max"], b["absolute_difference_improvement_per_job"]["median"]) == (timing["n"], timing["max_absolute_difference"], timing["median_absolute_difference"])
         and b["status_changes"] == timing["status_changes"] and b["acceptance_changes"] == timing["selection_changes"], "analyzer", "timing comparison differs")
    res = {"inconsistencies": bad, "files_hashed": {"primary": len(here), "repeat": len(here2)}, "n_planned": len(plans), "n_valid": len(rows), "missing": missing, "verdict": verdict, "mean_low_high": mine,
           "median": statistics.median(x), "sd": statistics.stdev(x), "min": min(x), "max": max(x), "n_improved": sum(v > 0 for v in x), "n_tied": sum(v == 0 for v in x), "n_at_least_1": sum(v >= 1 for v in x),
           "status": dict(Counter(r["status"] for r in rows)), "exceptions": [r["id"] for r in rows if r["exception"]], "original_exceptions": [r["id"] for r in rows if r["original_exception"]],
           "engineering_failures": [r["id"] for r in rows if r["engineering"]], "diagnostic_problems": [r["id"] for r in rows if not r["diagnostic_ok"]],
           "heuristics_rerun_and_compared": "--heuristics" in flags, "optimizer_loaded": "ortools" in sys.modules, "timing_repeat": timing}
    with open(out, "x", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(res, indent=1) + "\n")
    print(json.dumps(res, indent=1))
    return bool(bad)


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:]))
