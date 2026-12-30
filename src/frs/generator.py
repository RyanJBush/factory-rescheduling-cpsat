"""Minimal synthetic pilot-instance generator (feasibility pilot only; NOT the main benchmark).

All procedure constants below were fixed before any pilot result was observed.

Jobs/ops/machines : small = 8 x 3 on 4 machines; medium = 16 x 4 on 6 machines;
                    large (Milestone 2 development stress test only) = 24 x 5 on 8 machines.
Flexibility       : number of eligible machines per op ~ U{1,2} (low) or U{2,4} (high), capped at M;
                    machines drawn uniformly without replacement.
Durations         : base p ~ U{5..30}; machine-specific d = clip(round(p * U(0.8, 1.2)), 5, 30).
Due dates         : P_j = sum_k mean_m d_jkm (job workload), W = sum_j P_j (total workload),
                    d_j = ceil(P_j + c_j * W / M), c_j ~ U(a, b)  (TWK + congestion allowance);
                    profile "standard" (a, b) = (0.4, 1.0) (Milestone 1), "tight" = (0.1, 0.5) (M2 development).
Original schedule : bounded CP-SAT pass (deterministic-time budget 2.0, 10 s wall cap, 1 worker,
                    fixed seed) minimising
                    K * total tardiness + sum of op end times; validated independently.
                    Default K = |O| * H + 1 (lexicographic, Milestone 2 correction E). The saved
                    Milestone 1 instances were built with legacy K = H + 1 and are regenerated only
                    with original_objective="legacy_h_plus_1".
                    Since Milestone 2C, T_j = max(0, C_j - d_j) is exact. Milestone 1 and the original Milestone 2
                    instances were built with the lower-bound form (tardiness="legacy_lower_bound").
Outage            : t_o = round(U(0.2, 0.5) * Cmax_orig); failed machine uniform over machines with an
                    original assignment ending after t_o; duration = max(1, round(f * Cmax_orig)),
                    f = 0.10 (short) or 0.30 (long).
Seeds             : one random.Random(seed) stream per scenario; solver seeds fixed separately.
"""
from __future__ import annotations

import math
import random

from .accounting import original_accounting
from .model import Instance
from .solver import solve_original
from .validator import validate_original

SIZES = {"small": {"n_jobs": 8, "n_ops": 3, "n_machines": 4}, "medium": {"n_jobs": 16, "n_ops": 4, "n_machines": 6},
         "large": {"n_jobs": 24, "n_ops": 5, "n_machines": 8}}
FLEX = {"low": (1, 2), "high": (2, 4)}
OUTAGE_FRAC = {"short": 0.10, "long": 0.30}
DUR_RANGE = (5, 30)
DUE_ALLOWANCE = (0.4, 1.0)  # "standard" (Milestone 1)
DUE_PROFILES = {"standard": DUE_ALLOWANCE, "tight": (0.1, 0.5)}
OUTAGE_START_FRAC = (0.2, 0.5)
ORIGINAL_TIME_LIMIT_S = 10.0  # wall-clock hard cap
ORIGINAL_DET_LIMIT = 2.0  # CP-SAT deterministic-time budget (reproducible across runs)
ORIGINAL_SEED = 12345


def generate_instance(size: str, flex: str, seed: int, name: str, due_profile: str = "standard") -> tuple[Instance, random.Random]:
    cfg, rng = SIZES[size], random.Random(seed)
    machines = [f"M{i + 1}" for i in range(cfg["n_machines"])]
    lo, hi = FLEX[flex]
    jobs, P = [], {}
    for j in range(cfg["n_jobs"]):
        ops = []
        for k in range(cfg["n_ops"]):
            n_elig = min(rng.randint(lo, hi), len(machines))
            elig = sorted(rng.sample(machines, n_elig), key=lambda m: int(m[1:]))
            p = rng.randint(*DUR_RANGE)
            durs = {m: min(DUR_RANGE[1], max(DUR_RANGE[0], round(p * rng.uniform(0.8, 1.2)))) for m in elig}
            ops.append({"id": f"J{j + 1}.{k + 1}", "durations": durs})
        jid = f"J{j + 1}"
        P[jid] = sum(sum(o["durations"].values()) / len(o["durations"]) for o in ops)
        jobs.append({"id": jid, "due": None, "ops": ops})
    W = sum(P.values())
    for job in jobs:
        c = rng.uniform(*DUE_PROFILES[due_profile])
        job["due"] = math.ceil(P[job["id"]] + c * W / len(machines))
    meta = {"size": size, "flexibility": flex, "seed": seed, "generator": "frs.generator v1 (M1 pilot)",
            "total_workload_mean": round(W, 2)}
    if due_profile != "standard":  # keeps Milestone 1 instance dicts byte-identical
        meta["due_profile"] = due_profile
    inst = Instance.from_dict({"name": name, "machines": machines, "jobs": jobs, "meta": meta})
    inst.check_well_formed()
    return inst, rng  # the same RNG stream continues into outage selection


def make_scenario(size: str, flex: str, outage_level: str, seed: int, name: str, *, due_profile: str = "standard",
                  original_objective: str = "lexicographic", tardiness: str | None = None) -> dict:
    if tardiness is None:  # Milestone 1 regeneration must keep the model those instances were built with
        tardiness = "legacy_lower_bound" if original_objective == "legacy_h_plus_1" else "exact"
    inst, rng = generate_instance(size, flex, seed, name, due_profile)
    orig = solve_original(inst, time_limit=ORIGINAL_TIME_LIMIT_S, seed=ORIGINAL_SEED, workers=1,
                          deterministic_limit=ORIGINAL_DET_LIMIT, objective=original_objective,
                          tardiness=tardiness)
    if orig["assignments"] is None:
        raise RuntimeError(f"{name}: no original schedule found ({orig['status']})")
    original = {"assignments": orig["assignments"]}
    v = validate_original(inst.to_dict(), original)
    if not v["valid"]:
        raise RuntimeError(f"{name}: original schedule invalid: {v['errors']}")
    accounting = original_accounting(inst.to_dict(), original, orig, orig["tardiness_weight_K"], schedule_feasible=v["valid"],
                                     claim="returned_variables" if tardiness == "exact" else None)
    if accounting.get("issues"):  # an accepted exception is recorded, never hidden
        raise RuntimeError(f"{name}: original objective inconsistent with its schedule: {accounting}")
    cmax = v["metrics"]["makespan"]
    t_o = round(rng.uniform(*OUTAGE_START_FRAC) * cmax)
    candidates = sorted({a["machine"] for a in original["assignments"] if a["end"] > t_o}, key=lambda m: int(m[1:]))
    failed = rng.choice(candidates)
    dur = max(1, round(OUTAGE_FRAC[outage_level] * cmax))
    outage = {"machine": failed, "start": t_o, "end": t_o + dur}
    extra = {} if original_objective == "legacy_h_plus_1" and due_profile == "standard" else {
        "generator_version": "m2", "due_profile": due_profile, "original_objective": original_objective,
        "tardiness_weight_K": orig["tardiness_weight_K"]}
    if tardiness == "exact":  # legacy modes keep the original file schema
        extra |= {"generator_version": "m2c", "tardiness_formulation": tardiness, "original_objective_accounting": accounting}
    return {
        "id": name, **extra,
        "generator_config": {"size": size, **SIZES[size], "flexibility": flex, "flex_range": FLEX[flex],
                             "outage_level": outage_level, "outage_frac": OUTAGE_FRAC[outage_level],
                             "duration_range": DUR_RANGE, "due_allowance": DUE_PROFILES[due_profile],
                             "outage_start_frac": OUTAGE_START_FRAC},
        "seed": seed,
        "instance": inst.to_dict(),
        "original": original,
        "original_solve": {k: orig.get(k) for k in ("status", "objective", "best_bound", "solver_wall_time_s",
                                                    "deterministic_time", "total_wall_s", "time_limit_s",
                                                    "deterministic_limit", "seed", "workers")},
        "original_metrics": v["metrics"],
        "outage": outage,
    }


PILOT_DESIGN = [(s, f, o) for s in ("small", "medium") for f in ("low", "high") for o in ("short", "long")]
BASE_SEED = 20261211


def pilot_scenarios():
    for idx, (s, f, o) in enumerate(PILOT_DESIGN):
        yield f"pilot_{idx + 1:02d}_{s}_{f}_{o}", s, f, o, BASE_SEED + 1000 * idx
