"""Outage semantics: classify the original schedule at the outage instant.

Policy (approved provisional, Milestone 0):
* completed   : original end <= t_o                         -> kept unchanged
* frozen      : start < t_o < end on a HEALTHY machine       -> continues unchanged
* interrupted : start < t_o < end on the FAILED machine      -> fragment [start, t_o) recorded as lost work;
                                                                full restart required (start >= t_o)
* unstarted   : start >= t_o (incl. start == t_o)            -> may be rescheduled (start >= t_o)

Reschedulable set U = interrupted + unstarted. Downtime is [t_o, t_r) on the failed machine; an
operation may start on the failed machine exactly at t_r.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .model import Instance

COMPLETED, FROZEN, INTERRUPTED, UNSTARTED = "completed", "frozen", "interrupted", "unstarted"


@dataclass
class RescheduleContext:
    instance: Instance
    original: dict  # op -> {"op","machine","start","end"}
    outage: dict
    status: dict  # op -> one of the four classes
    fixed: list = field(default_factory=list)  # executions that cannot change (completed + frozen)
    fragments: list = field(default_factory=list)  # lost processing of interrupted operations
    U: list = field(default_factory=list)  # reschedulable op ids, sorted by original start

    @property
    def t_o(self) -> int:
        return self.outage["start"]

    @property
    def t_r(self) -> int:
        return self.outage["end"]

    @property
    def failed(self) -> str:
        return self.outage["machine"]

    def original_start(self) -> dict:
        return {o: a["start"] for o, a in self.original.items()}


def classify(instance: Instance, original: dict, outage: dict) -> RescheduleContext:
    if outage["machine"] not in instance.machines:
        raise ValueError("outage machine unknown")
    if not (0 <= outage["start"] < outage["end"]):
        raise ValueError("outage must satisfy 0 <= start < end")
    orig = {a["op"]: dict(a) for a in original["assignments"]}
    if set(orig) != set(instance.op_map()):
        raise ValueError("original schedule must contain every operation exactly once")
    t_o, failed = outage["start"], outage["machine"]
    ctx = RescheduleContext(instance=instance, original=orig, outage=dict(outage), status={})
    for op, a in orig.items():
        if a["end"] <= t_o:
            s = COMPLETED
        elif a["start"] < t_o:
            s = INTERRUPTED if a["machine"] == failed else FROZEN
        else:
            s = UNSTARTED
        ctx.status[op] = s
        if s == COMPLETED:
            ctx.fixed.append({**a, "status": "completed"})
        elif s == FROZEN:
            ctx.fixed.append({**a, "status": "frozen"})
        elif s == INTERRUPTED:
            ctx.fragments.append({"op": op, "machine": a["machine"], "start": a["start"], "end": t_o})
    ctx.U = sorted((o for o, s in ctx.status.items() if s in (INTERRUPTED, UNSTARTED)), key=lambda o: (orig[o]["start"], o))
    return ctx


def assemble(ctx: RescheduleContext, rescheduled: dict) -> dict:
    """Build a revised-schedule artifact from {op: (machine, start)} for every op in U."""
    opm = ctx.instance.op_map()
    execs = [dict(e) for e in ctx.fixed]
    for o in ctx.U:
        m, s = rescheduled[o]
        execs.append({"op": o, "machine": m, "start": int(s), "end": int(s) + opm[o].durations[m], "status": "rescheduled"})
    execs.sort(key=lambda e: (e["start"], e["machine"], e["op"]))
    return {"executions": execs, "fragments": [dict(f) for f in ctx.fragments]}
