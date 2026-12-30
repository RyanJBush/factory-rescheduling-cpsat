"""Stability-constrained CP-SAT rescheduling model.

Decision variables (for every o in U and every eligible machine m):
  s_o, e_o            integer start / end, t_o <= s_o
  x_om                presence literal, ExactlyOne over m
  I_om                optional fixed-size interval (s_o, d_om, x_om); e_o = s_o + d_om if x_om
Constraints:
  NoOverlap per machine over {I_om} + fixed intervals of frozen ops (end > t_o) + downtime [t_o, t_r)
  job precedence s_next >= e_prev (e_prev constant if prev is completed/frozen)
  dev_o = |s_o - orig_start_o|  (AddAbsEquality);  sum dev_o <= D_max
Objective: minimise sum_j T_j with T_j = max(0, C_j - due_j) enforced exactly (AddMaxEquality).

Until Milestone 2C the model only had T_j >= C_j - due_j and T_j >= 0. That has the same optimum, but a feasible
incumbent of an unfinished solve could carry T_j above the true tardiness
(docs/M2C_TARDINESS_CORRECTION_2026-12-29.md). The exact form fixes the returned variables. It does not guarantee
that CP-SAT's reported objective_value equals the objective at those variables when a solve stops early, so both
are recorded (frs.accounting). The old form is kept as "legacy_lower_bound" only to
regenerate instances built with it and as a negative control.

The repair schedule may be passed as a solution *hint*; a hint is not a guaranteed incumbent.
"""
from __future__ import annotations

import math
import time
from collections import defaultdict

from ortools.sat.python import cp_model

from .outage import RescheduleContext


TARDINESS_FORMULATIONS = ("exact", "legacy_lower_bound")


def _reported(value: float):
    """(rounded field, unrounded value) of a solver-reported number; a non-finite one is kept visible as text."""
    return (int(round(value)), value) if math.isfinite(value) else (None, str(value))


def add_tardiness(model: cp_model.CpModel, name: str, completion, due: int, H: int, formulation: str = "exact"):
    """Tardiness variable of one job. ``completion`` is an end-time variable, or an int for a fixed job."""
    if formulation not in TARDINESS_FORMULATIONS:
        raise ValueError(f"unknown tardiness formulation {formulation!r}")
    t = model.new_int_var(0, H, name)
    if formulation == "exact":
        model.add_max_equality(t, [0, completion - due])
    else:
        model.add(t >= completion - due)
    return t


def horizon(ctx: RescheduleContext) -> int:
    opm = ctx.instance.op_map()
    orig_start = ctx.original_start()
    base = max([ctx.t_r] + [e["end"] for e in ctx.fixed] + [orig_start[o] for o in ctx.U])
    return base + sum(max(opm[o].durations.values()) for o in ctx.U)


def build_reschedule_model(ctx: RescheduleContext, d_max: int | None, *, hint: dict | None = None,
                           tardiness: str = "exact") -> dict:
    """Build the model; returned with its variables so that tests can add probing constraints."""
    inst, U = ctx.instance, ctx.U
    opm = inst.op_map()
    orig_start = ctx.original_start()
    fixed_end = {e["op"]: e["end"] for e in ctx.fixed}
    H = horizon(ctx)

    model = cp_model.CpModel()
    per_machine = defaultdict(list)
    s, e, x = {}, {}, {}
    for o in U:
        s[o] = model.new_int_var(ctx.t_o, H, f"s_{o}")
        e[o] = model.new_int_var(ctx.t_o, H, f"e_{o}")
        lits = []
        for m, d in sorted(opm[o].durations.items()):
            b = model.new_bool_var(f"x_{o}_{m}")
            per_machine[m].append(model.new_optional_fixed_size_interval_var(s[o], d, b, f"I_{o}_{m}"))
            model.add(e[o] == s[o] + d).only_enforce_if(b)
            x[(o, m)] = b
            lits.append(b)
        model.add_exactly_one(lits)
    for f in ctx.fixed:
        if f["end"] > ctx.t_o:  # completed ops end <= t_o <= any revised start, so they cannot conflict
            per_machine[f["machine"]].append(
                model.new_fixed_size_interval_var(f["start"], f["end"] - f["start"], f"fixed_{f['op']}"))
    per_machine[ctx.failed].append(model.new_fixed_size_interval_var(ctx.t_o, ctx.t_r - ctx.t_o, "downtime"))
    for m in inst.machines:
        if per_machine[m]:
            model.add_no_overlap(per_machine[m])

    for j in inst.jobs:
        for a, b in zip(j.ops, j.ops[1:]):
            if b.id in s:
                model.add(s[b.id] >= (e[a.id] if a.id in e else fixed_end[a.id]))

    tard = []
    for j in inst.jobs:
        last = j.ops[-1].id
        C = e[last] if last in e else fixed_end[last]
        tard.append(add_tardiness(model, f"T_{j.id}", C, j.due, H, tardiness))
    devs = []
    for o in U:
        dv = model.new_int_var(0, H, f"dev_{o}")
        model.add_abs_equality(dv, s[o] - orig_start[o])
        devs.append(dv)
    if d_max is not None:
        model.add(sum(devs) <= d_max)
    model.minimize(sum(tard))

    if hint:
        for o, (m, st) in hint.items():
            model.add_hint(s[o], st)
            for (oo, mm), b in x.items():
                if oo == o:
                    model.add_hint(b, mm == m)
    return {"model": model, "s": s, "e": e, "x": x, "tard": tard, "devs": devs, "H": H}


def solve_reschedule(ctx: RescheduleContext, d_max: int | None, *, time_limit: float = 2.0, seed: int = 12345,
                     workers: int = 1, hint: dict | None = None, log: bool = False, tardiness: str = "exact") -> dict:
    """Return a result dict; ``assignment`` is {op: (machine, start)} when a solution exists."""
    t_build = time.perf_counter()
    inst, U = ctx.instance, ctx.U
    built = build_reschedule_model(ctx, d_max, hint=hint, tardiness=tardiness)
    model, s, x, tard, devs, H = (built[k] for k in ("model", "s", "x", "tard", "devs", "H"))

    solver = cp_model.CpSolver()
    p = solver.parameters
    p.max_time_in_seconds = float(time_limit)
    p.num_workers = int(workers)
    p.random_seed = int(seed)
    p.log_search_progress = bool(log)
    build_s = time.perf_counter() - t_build
    t_solve = time.perf_counter()
    status = solver.solve(model)
    solve_wall_s = time.perf_counter() - t_solve

    res = {
        "status": solver.status_name(status),
        "objective": None, "best_bound": None, "assignment": None,
        "solver_wall_time_s": solver.wall_time, "solver_user_time_s": solver.user_time,
        "solve_call_wall_s": solve_wall_s, "model_build_s": build_s,
        "num_branches": solver.num_branches, "num_conflicts": solver.num_conflicts,
        "params": {"max_time_in_seconds": p.max_time_in_seconds, "num_workers": p.num_workers,
                   "random_seed": p.random_seed, "hint_provided": bool(hint)},
        "horizon": H, "d_max": d_max, "num_reschedulable": len(U), "tardiness_formulation": tardiness,
    }
    if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        res["objective"], res["raw_objective_value"] = _reported(solver.objective_value)
        res["best_bound"], res["raw_best_bound"] = _reported(solver.best_objective_bound)
        res["assignment"] = {o: (next(m for (oo, m), b in x.items() if oo == o and solver.boolean_value(b)), solver.value(s[o]))
                             for o in U}
        res["solver_job_tardiness"] = {j.id: solver.value(t) for j, t in zip(inst.jobs, tard)}
        res["solver_stability"] = int(sum(solver.value(d) for d in devs))
    return res


ORIGINAL_OBJECTIVES = ("lexicographic", "legacy_h_plus_1")
EXACT_FLOAT_LIMIT = 2 ** 53  # CP-SAT reports objective_value as a double; keep every objective exactly representable


def original_objective_weight(instance, mode: str = "lexicographic") -> dict:
    """Tardiness weight K for the original-schedule objective K * sum_j T_j + sum_o E_o.

    Lexicographic sufficiency (mode "lexicographic", K = |O| * H + 1, H = sum_o max_m d_om):
    every end-time variable has domain [0, H], so 0 <= sum_o E_o <= |O| * H. For two feasible
    schedules with integer total tardiness T1 < T2 (so T2 >= T1 + 1):
        K*T2 + E2 >= K*T1 + K + 0 = K*T1 + |O|*H + 1 > K*T1 + E1,
    hence any reduction of total tardiness outweighs every possible change in compactness.
    Upper bound of the objective: K * |J| * H + |O| * H (each T_j <= H); it must stay below 2**53.
    Mode "legacy_h_plus_1" (K = H + 1) reproduces the Milestone 1 instances only; it is NOT lexicographic.
    Priority is a property of the objective function; it does not imply optimality was proven under a
    limited solver budget (that is reported separately by the solver status).
    """
    if mode not in ORIGINAL_OBJECTIVES:
        raise ValueError(f"unknown original objective mode {mode!r}")
    ops = instance.operations
    H = sum(max(o.durations.values()) for o in ops)
    K = len(ops) * H + 1 if mode == "lexicographic" else H + 1
    bound = K * len(instance.jobs) * H + len(ops) * H
    if bound >= EXACT_FLOAT_LIMIT:
        raise ValueError(f"original objective bound {bound} exceeds 2**53; use a two-stage solve instead")
    return {"mode": mode, "K": K, "H": H, "n_ops": len(ops), "objective_upper_bound": bound}


def build_original_model(instance, *, objective: str = "lexicographic", tardiness: str = "exact") -> dict:
    """Build the original-schedule model; returned with its variables so that tests can probe it."""
    ops = instance.operations
    H = sum(max(o.durations.values()) for o in ops)
    model = cp_model.CpModel()
    per_machine = defaultdict(list)
    s, e, x = {}, {}, {}
    for o in ops:
        s[o.id] = model.new_int_var(0, H, f"s_{o.id}")
        e[o.id] = model.new_int_var(0, H, f"e_{o.id}")
        lits = []
        for m, d in sorted(o.durations.items()):
            b = model.new_bool_var(f"x_{o.id}_{m}")
            per_machine[m].append(model.new_optional_fixed_size_interval_var(s[o.id], d, b, f"I_{o.id}_{m}"))
            model.add(e[o.id] == s[o.id] + d).only_enforce_if(b)
            x[(o.id, m)] = b
            lits.append(b)
        model.add_exactly_one(lits)
    for m in instance.machines:
        if per_machine[m]:
            model.add_no_overlap(per_machine[m])
    tard = []
    for j in instance.jobs:
        for a, b in zip(j.ops, j.ops[1:]):
            model.add(s[b.id] >= e[a.id])
        tard.append(add_tardiness(model, f"T_{j.id}", e[j.ops[-1].id], j.due, H, tardiness))
    weight = original_objective_weight(instance, objective)
    assert weight["H"] == H
    model.minimize(weight["K"] * sum(tard) + sum(e.values()))
    return {"model": model, "s": s, "e": e, "x": x, "tard": tard, "weight": weight, "H": H}


def solve_original(instance, *, time_limit: float = 3.0, seed: int = 12345, workers: int = 1,
                   deterministic_limit: float | None = None, objective: str = "lexicographic",
                   tardiness: str = "exact") -> dict:
    """Bounded CP-SAT pass for a reasonable (not intentionally poor) original schedule.

    Objective: K * total_tardiness + sum of operation end times, with K from original_objective_weight.
    Default "lexicographic" (Milestone 2 correction E): tardiness strictly first, then compactness.
    "legacy_h_plus_1" is kept only to reproduce the saved Milestone 1 instances.
    """
    t0 = time.perf_counter()
    ops = instance.operations
    built = build_original_model(instance, objective=objective, tardiness=tardiness)
    model, s, e, x, tard, weight = (built[k] for k in ("model", "s", "e", "x", "tard", "weight"))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = float(time_limit)
    solver.parameters.num_workers = int(workers)
    solver.parameters.random_seed = int(seed)
    if deterministic_limit is not None:  # reproducible budget; wall-clock limit stays as a hard cap
        solver.parameters.max_deterministic_time = float(deterministic_limit)
    status = solver.solve(model)
    out = {"status": solver.status_name(status), "solver_wall_time_s": solver.wall_time,
           "deterministic_time": solver.deterministic_time if hasattr(solver, "deterministic_time") else None,
           "total_wall_s": None, "assignments": None, "time_limit_s": time_limit,
           "deterministic_limit": deterministic_limit, "seed": seed, "workers": workers,
           "objective_mode": objective, "tardiness_weight_K": weight["K"], "tardiness_formulation": tardiness}
    if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        asg = []
        for o in ops:
            m = next(mm for (oo, mm), b in x.items() if oo == o.id and solver.boolean_value(b))
            st = solver.value(s[o.id])
            asg.append({"op": o.id, "machine": m, "start": st, "end": st + o.durations[m]})
        asg.sort(key=lambda a: (a["start"], a["machine"]))
        out["assignments"] = asg
        out["objective"], out["raw_objective_value"] = _reported(solver.objective_value)
        out["best_bound"], out["raw_best_bound"] = _reported(solver.best_objective_bound)
        out["solver_job_tardiness"] = {j.id: solver.value(t) for j, t in zip(instance.jobs, tard)}
        out["solver_sum_of_ends"] = int(sum(solver.value(v) for v in e.values()))
        # the solver's own tardiness variables; the schedule's tardiness is recomputed by the callers
        out["total_tardiness"] = int(sum(solver.value(t) for t in tard))
    out["total_wall_s"] = time.perf_counter() - t0
    return out
