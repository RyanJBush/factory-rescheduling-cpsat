"""Exhaustive reference optimiser for tiny rescheduling instances.

Independent of the CP-SAT formulation and of ``frs.outage``: it works on raw dicts, re-derives the
outage classification, and enumerates EVERY machine choice and EVERY integer start time in
[t_o, H] for each reschedulable operation (depth-first, ops ordered by job position so that
predecessors are placed first). Because all data are integers, exhaustive integer enumeration over
a sufficient horizon is exact. Only usable for |U| <= ~3-4 with short horizons.
"""
from __future__ import annotations

from collections import defaultdict


def brute_force(instance: dict, original: dict, outage: dict, d_max: int | None, horizon: int) -> dict:
    fm, t_o, t_r = outage["machine"], outage["start"], outage["end"]
    orig = {a["op"]: a for a in original["assignments"]}
    dur, job_of, pos, due = {}, {}, {}, {}
    for j in instance["jobs"]:
        due[j["id"]] = j["due"]
        for k, o in enumerate(j["ops"]):
            dur[o["id"]], job_of[o["id"]], pos[o["id"]] = o["durations"], j["id"], k
    busy = defaultdict(list)  # machine -> [(s, e)] occupied after t_o
    end = {}
    U = []
    for op, a in orig.items():
        if a["end"] <= t_o:
            end[op] = a["end"]
        elif a["start"] < t_o and a["machine"] != fm:  # healthy in-progress: frozen
            end[op] = a["end"]
            busy[a["machine"]].append((a["start"], a["end"]))
        else:  # interrupted or unstarted
            U.append(op)
    busy[fm].append((t_o, t_r))
    U.sort(key=lambda o: (job_of[o], pos[o]))
    prev = {}
    for j in instance["jobs"]:
        for a, b in zip(j["ops"], j["ops"][1:]):
            prev[b["id"]] = a["id"]
    last = {j["id"]: j["ops"][-1]["id"] for j in instance["jobs"]}

    best = {"tardiness": None, "assignment": None, "stability": None}
    stats = {"leaves": 0, "feasible": 0}
    cur = {}

    def free(m, s, e):
        return all(e <= bs or be <= s for bs, be in busy[m])

    def rec(i, dev):
        if i == len(U):
            stats["leaves"] += 1
            stats["feasible"] += 1
            tt = sum(max(0, end[last[j]] - due[j]) for j in due)
            if best["tardiness"] is None or tt < best["tardiness"] or (tt == best["tardiness"] and dev < best["stability"]):
                best.update(tardiness=tt, assignment=dict(cur), stability=dev)
            return
        o = U[i]
        lo = t_o
        if o in prev:
            lo = max(lo, end[prev[o]])
        for m in sorted(dur[o]):
            d = dur[o][m]
            for s in range(lo, horizon + 1):
                nd = dev + abs(s - orig[o]["start"])
                if d_max is not None and nd > d_max:
                    if s >= orig[o]["start"]:
                        break  # deviation only grows from here
                    continue
                if not free(m, s, s + d):
                    continue
                busy[m].append((s, s + d))
                end[o] = s + d
                cur[o] = (m, s)
                rec(i + 1, nd)
                busy[m].pop()
                del cur[o]
                del end[o]

    rec(0, 0)
    return {**best, "stats": stats, "U": U, "horizon": horizon}
