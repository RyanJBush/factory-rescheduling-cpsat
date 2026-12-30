"""Baseline B: deterministic earliest-due-date (EDD) flexible dispatching with a Giffler-Thompson window.

Information assumption: the same as the CP-SAT model and Baseline A. At the outage instant t_o the
outage machine, the recovery time t_r, all processing times, eligibilities and due dates are known.
CP-SAT results are never consulted.

Fixed commitments: completed and frozen operations keep their original intervals; the lost fragment of an
interrupted operation occupies [s_orig, t_o) on the failed machine; downtime is [t_o, t_r).
Every reschedulable operation (set U) starts at or after t_o, so the earliest time a NEW operation can
start on machine m is
    avail[m] = max(t_o, end of frozen operations on m, t_r if m is the failed machine).
Machines are loaded append-only (each newly scheduled operation starts at or after the machine's
previous end), which together with the rule above guarantees no overlap with commitments.

Rule (one operation per iteration until U is exhausted):
  1. Ready set R: for every job, its first unscheduled operation in U. Its release r_o is t_o, or the
     (revised) end of its job predecessor.
  2. Machine selection per ready op: for each eligible m, est = max(r_o, avail[m]), ect = est + d_om.
     The op's machine is the one with the smallest (ect, est, machine index).
  3. Window: C* = min over R of ect_o. Conflict set S = {o in R : est_o < C*} (operations that could
     start before the earliest possible completion; standard Giffler-Thompson active-schedule window).
  4. Priority (EDD): choose o* in S minimising (due date of its job, ect_o, job index). Each job has at
     most one ready operation, so job index makes the order total.
  5. Schedule o* on its machine at est; update avail and the job's release.
Tie-breakers are total and use only instance data, so the result is deterministic.

Baseline B ignores the stability budget by design; admissibility (D_B <= D_max) is evaluated by the
pipeline. Its unrestricted performance is always reported.
"""
from __future__ import annotations

from .outage import RescheduleContext, assemble


def edd_dispatch(ctx: RescheduleContext, trace: list | None = None) -> dict:
    """Return the Baseline B revised schedule; append per-step decisions to ``trace`` if given."""
    inst = ctx.instance
    opm = inst.op_map()
    mindex = {m: i for i, m in enumerate(inst.machines)}
    avail = {m: ctx.t_o for m in inst.machines}
    for e in ctx.fixed:
        if e["end"] > ctx.t_o:  # frozen operations still occupy their machine
            avail[e["machine"]] = max(avail[e["machine"]], e["end"])
    avail[ctx.failed] = max(avail[ctx.failed], ctx.t_r)
    end = {e["op"]: e["end"] for e in ctx.fixed}

    in_u = set(ctx.U)
    queues, due, jindex, release = {}, {}, {}, {}
    for ji, j in enumerate(inst.jobs):
        ops = [o.id for o in j.ops]
        q = [o for o in ops if o in in_u]
        if not q:
            continue
        k = ops.index(q[0])
        if ops[k:] != q:
            raise ValueError(f"job {j.id}: reschedulable operations must be a suffix of the job")
        queues[j.id], due[j.id], jindex[j.id] = q, j.due, ji
        release[j.id] = max(ctx.t_o, end[ops[k - 1]]) if k > 0 else ctx.t_o

    chosen = {}
    while queues:
        options = {}
        for jid, q in queues.items():
            o = q[0]
            best = min((max(release[jid], avail[m]) + d, max(release[jid], avail[m]), mindex[m], m)
                       for m, d in opm[o].durations.items())
            options[jid] = (o, best[3], best[1], best[0])  # op, machine, est, ect
        c_star = min(v[3] for v in options.values())
        conflict = [jid for jid, v in options.items() if v[2] < c_star]
        jid = min(conflict, key=lambda j: (due[j], options[j][3], jindex[j]))
        o, m, est, ect = options[jid]
        chosen[o] = (m, est)
        if trace is not None:
            trace.append({"op": o, "machine": m, "start": est, "end": ect, "c_star": c_star, "conflict": len(conflict)})
        avail[m] = ect
        end[o] = ect
        release[jid] = ect
        queues[jid].pop(0)
        if not queues[jid]:
            del queues[jid]
    return assemble(ctx, chosen)
