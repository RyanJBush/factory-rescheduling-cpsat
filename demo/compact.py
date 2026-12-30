"""Turn a scenario and its decision record into the small structure the page draws. Nothing is recalculated for display
except the lateness of each job, which follows directly from the schedule."""

from __future__ import annotations

KINDS = {"completed": 0, "frozen": 1, "rescheduled": 2}


def _schedule(instance: dict, rows: list) -> list:
    """[[operation, machine index, start, end, kind], ...] in start order."""
    machine = {m: i for i, m in enumerate(instance["machines"])}
    out = [[r["op"], machine[r["machine"]], r["start"], r["end"], KINDS.get(r.get("status"), 0)] for r in rows]
    return sorted(out, key=lambda r: (r[2], r[1]))


def compact(scenario: dict, result: dict) -> dict:
    inst, cfg, solver = scenario["instance"], scenario["generator_config"], result["solver"]
    machine = {m: i for i, m in enumerate(inst["machines"])}
    methods = {}
    for name in ("A", "B"):
        b = result["baselines"][name]
        methods[name] = {"rows": _schedule(inst, b["schedule"]["executions"]), "T": b["total_tardiness"], "D": b["stability"], "valid": b["valid"], "admissible": b["admissible"]}
    final = result["final_validation"]["metrics"]
    methods["final"] = {
        "rows": _schedule(inst, result["final"]["executions"]),
        "T": final["total_tardiness"],
        "D": final["stability"],
        "valid": result["final_validation"]["valid"],
        "admissible": result["final_admissible"],
    }
    return {
        "id": scenario["id"],
        "seed": scenario["seed"],
        "size": cfg["size"],
        "flexibility": cfg["flexibility"],
        "outage_level": cfg["outage_level"],
        "due": scenario["due_profile"],
        "machines": inst["machines"],
        "jobs": [{"id": j["id"], "due": j["due"], "last": j["ops"][-1]["id"]} for j in inst["jobs"]],
        "outage": [machine[scenario["outage"]["machine"]], scenario["outage"]["start"], scenario["outage"]["end"]],
        "lost": [[f["op"], machine[f["machine"]], f["start"], f["end"]] for f in result["final"]["fragments"]],
        "original": {"rows": _schedule(inst, scenario["original"]["assignments"]), "T": scenario["original_metrics"]["total_tardiness"]},
        "methods": methods,
        "budget": result["d_max"],
        "best": result["best_heuristic"],
        "source": result["final_source"],
        "reason": result["fallback_reason"],
        "failure": result["engineering_failure_reason"],
        "exception": result["objective_accounting"].get("exception_invoked", False),
        "solver": {"status": solver["status"], "bound": solver["best_bound"], "seconds": round(solver["solver_wall_time_s"], 4), "limit": solver["params"]["max_time_in_seconds"]},
        "seconds": round(result["end_to_end_s"], 4),
    }
