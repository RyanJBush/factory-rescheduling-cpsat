"""Minimal original-order right-shift repair (pilot reference only).

* Every operation keeps its original machine (the failed machine recovers, so this is always possible).
* Relative processing order on every machine is the original order.
* Operations are never moved earlier than their original start (classic right-shift).
* Each op in U starts at the earliest time satisfying, in order of original start:
    s >= original start, s >= t_o, s >= end of job predecessor (revised),
    s >= end of the previous operation on the same machine (revised), and
    s >= t_r if the machine is the failed one (the outage window [t_o, t_r) is unavailable and s >= t_o).
Interrupted operations restart for their full duration. Processing in original-start order is a
valid topological order of job and machine precedences because the original schedule is feasible.
"""
from __future__ import annotations

from .outage import RescheduleContext, assemble


def right_shift(ctx: RescheduleContext) -> dict:
    opm = ctx.instance.op_map()
    end = {e["op"]: e["end"] for e in ctx.fixed}  # revised end times known so far
    machine_free = {m: 0 for m in ctx.instance.machines}
    for e in ctx.fixed:
        machine_free[e["machine"]] = max(machine_free[e["machine"]], e["end"])
    for f in ctx.fragments:
        machine_free[f["machine"]] = max(machine_free[f["machine"]], f["end"])
    pred = {}
    for j in ctx.instance.jobs:
        for a, b in zip(j.ops, j.ops[1:]):
            pred[b.id] = a.id
    chosen = {}
    for o in ctx.U:  # sorted by original start
        a = ctx.original[o]
        m = a["machine"]
        s = max(a["start"], ctx.t_o, machine_free[m])
        if o in pred:
            s = max(s, end[pred[o]])
        if m == ctx.failed:
            s = max(s, ctx.t_r)
        d = opm[o].durations[m]
        chosen[o] = (m, s)
        end[o] = s + d
        machine_free[m] = s + d
    return assemble(ctx, chosen)
