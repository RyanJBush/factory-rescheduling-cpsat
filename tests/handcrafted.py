"""Handcrafted correctness scenarios with hand-derived expected outputs.

Each case: instance (raw dict), original schedule, outage, and ``expected`` values derived by hand
(derivations in the docstrings / FORMULATION.md). Durations are written {machine: minutes}.
"""
from __future__ import annotations


def inst(name, machines, jobs):
    return {"name": name, "machines": machines,
            "jobs": [{"id": jid, "due": due, "ops": [{"id": oid, "durations": d} for oid, d in ops]} for jid, due, ops in jobs],
            "meta": {"source": "handcrafted"}}


def sched(instance, rows):
    dur = {o["id"]: o["durations"] for j in instance["jobs"] for o in j["ops"]}
    return {"assignments": [{"op": op, "machine": m, "start": s, "end": s + dur[op][m]} for op, m, s in rows]}


CASES = {}


def case(fn):
    c = fn()
    c["doc"] = (fn.__doc__ or "").strip()
    CASES[fn.__name__] = c
    return fn


@case
def c01_no_outage_zero_tardiness():
    """Ordinary feasible no-outage schedule; zero tardiness. Checklist #1, #11.
    M1: A1[0,3) B2[4,7); M2: B1[0,4) A2[4,6). Dues 6 and 7 are met exactly."""
    i = inst("c01", ["M1", "M2"], [("J1", 6, [("A1", {"M1": 3}), ("A2", {"M2": 2})]),
                                   ("J2", 7, [("B1", {"M2": 4}), ("B2", {"M1": 3})])])
    return {"instance": i, "original": sched(i, [("A1", "M1", 0), ("B1", "M2", 0), ("A2", "M2", 4), ("B2", "M1", 4)]),
            "outage": None, "expected": {"original_tardiness": 0, "original_optimum_tardiness": 0}}


@case
def c02_idle_machine_outage():
    """Outage on an idle machine (M1 idle after t=4; outage [5,8)). B2 is a healthy in-progress op
    (3<5<6 on M2) -> frozen; B3 unstarted on M2 keeps [6,8). Repair = original, D_max = 0. Checklist #2, #7, #11."""
    i = inst("c02", ["M1", "M2"], [("J1", 4, [("A1", {"M1": 4})]),
                                   ("J2", 8, [("B1", {"M2": 3}), ("B2", {"M2": 3}), ("B3", {"M2": 2})])])
    return {"instance": i, "original": sched(i, [("A1", "M1", 0), ("B1", "M2", 0), ("B2", "M2", 3), ("B3", "M2", 6)]),
            "outage": {"machine": "M1", "start": 5, "end": 8},
            "expected": {"classification": {"A1": "completed", "B1": "completed", "B2": "frozen", "B3": "unstarted"},
                         "fragments": [], "repair": {"B3": ("M2", 6)}, "repair_tardiness": 0, "d_max": 0,
                         "optimal_tardiness": 0, "fallback": True}}


@case
def c03_interrupt_no_alternative_downstream():
    """Outage M1 [2,6) interrupts A1 (M1 only) running [0,4). Fragment M1 [0,2) is lost; A1 restarts in
    full at t_r=6 -> [6,10); downstream A2 waits -> [10,13). T = 13-7 = 6; D = 6 + 6 = 12.
    No alternative exists, so CP-SAT cannot improve -> fallback. Checklist #3, #8, #10."""
    i = inst("c03", ["M1", "M2"], [("J1", 7, [("A1", {"M1": 4}), ("A2", {"M2": 3})])])
    return {"instance": i, "original": sched(i, [("A1", "M1", 0), ("A2", "M2", 4)]),
            "outage": {"machine": "M1", "start": 2, "end": 6},
            "expected": {"classification": {"A1": "interrupted", "A2": "unstarted"},
                         "fragments": [{"op": "A1", "machine": "M1", "start": 0, "end": 2}],
                         "repair": {"A1": ("M1", 6), "A2": ("M2", 10)}, "repair_tardiness": 6, "d_max": 12,
                         "optimal_tardiness": 6, "fallback": True}}


@case
def c04_end_exactly_at_outage():
    """A1 runs [0,5) on M1, outage M1 starts at 5: A1 is COMPLETED (half-open), no fragment.
    A2 on healthy M2 keeps [5,7). Repair = original; T = 0. Checklist #4."""
    i = inst("c04", ["M1", "M2"], [("J1", 7, [("A1", {"M1": 5}), ("A2", {"M2": 2})]),
                                   ("J2", 4, [("B1", {"M2": 4})])])
    return {"instance": i, "original": sched(i, [("A1", "M1", 0), ("B1", "M2", 0), ("A2", "M2", 5)]),
            "outage": {"machine": "M1", "start": 5, "end": 9},
            "expected": {"classification": {"A1": "completed", "B1": "completed", "A2": "unstarted"},
                         "fragments": [], "repair": {"A2": ("M2", 5)}, "repair_tardiness": 0, "d_max": 0,
                         "optimal_tardiness": 0, "fallback": True}}


@case
def c05_start_exactly_at_outage_reassign():
    """B1 originally starts exactly at t_o=3 on M1 -> NOT started (no fragment). Repair keeps M1 and waits
    for recovery: [6,10), T=3, D=3. CP-SAT reassigns to M2 at 3: [3,9), T=2, deviation 0. Checklist #5, #9."""
    i = inst("c05", ["M1", "M2"], [("J1", 3, [("A1", {"M1": 3})]),
                                   ("J2", 7, [("B1", {"M1": 4, "M2": 6})])])
    return {"instance": i, "original": sched(i, [("A1", "M1", 0), ("B1", "M1", 3)]),
            "outage": {"machine": "M1", "start": 3, "end": 6},
            "expected": {"classification": {"A1": "completed", "B1": "unstarted"}, "fragments": [],
                         "repair": {"B1": ("M1", 6)}, "repair_tardiness": 3, "d_max": 3,
                         "optimal_tardiness": 2, "fallback": False, "final": {"B1": ("M2", 3)}}}


@case
def c06_start_exactly_at_recovery():
    """B1 (M1 only) cannot run during [4,7); it starts exactly at recovery t_r=7 -> [7,9). T=3, D=3.
    Checklist #6, #8."""
    i = inst("c06", ["M1"], [("J1", 4, [("A1", {"M1": 4})]), ("J2", 6, [("B1", {"M1": 2})])])
    return {"instance": i, "original": sched(i, [("A1", "M1", 0), ("B1", "M1", 4)]),
            "outage": {"machine": "M1", "start": 4, "end": 7},
            "expected": {"classification": {"A1": "completed", "B1": "unstarted"}, "fragments": [],
                         "repair": {"B1": ("M1", 7)}, "repair_tardiness": 3, "d_max": 3,
                         "optimal_tardiness": 3, "fallback": True}}


@case
def c07_frozen_healthy_inprogress_interrupt_reassign():
    """A1 runs [0,6) on healthy M2 at t_o=4 -> frozen, must stay. B2 runs [3,7) on failed M1 -> interrupted,
    fragment M1 [3,4). Repair restarts B2 on M1 at t_r=8 -> [8,12), T=5, D=5. CP-SAT moves B2 to M2 after the
    frozen A1: [6,10), T=3, deviation 3 <= 5. Checklist #3, #7, #9."""
    i = inst("c07", ["M1", "M2"], [("J1", 6, [("A1", {"M2": 6, "M1": 6})]),
                                   ("J2", 7, [("B1", {"M1": 3}), ("B2", {"M1": 4, "M2": 4})])])
    return {"instance": i, "original": sched(i, [("A1", "M2", 0), ("B1", "M1", 0), ("B2", "M1", 3)]),
            "outage": {"machine": "M1", "start": 4, "end": 8},
            "expected": {"classification": {"A1": "frozen", "B1": "completed", "B2": "interrupted"},
                         "fragments": [{"op": "B2", "machine": "M1", "start": 3, "end": 4}],
                         "repair": {"B2": ("M1", 8)}, "repair_tardiness": 5, "d_max": 5,
                         "optimal_tardiness": 3, "fallback": False, "final": {"B2": ("M2", 6)}}}


@case
def c08_binding_stability_budget():
    """Budget-binding tiny instance (hand-derived, also brute-forced).
    Outage M1 [2,5) interrupts A1 (fragment M1 [0,2)). Repair: A1 M1 [5,8) (T1=5), B1 stays M2 [10,14) (T2=6);
    total 11, D_max = 5.
    With D <= 5: A1 on M2 at s, B1 after it at b >= s+5 with s + (10-b) <= 5 -> min T = s+b-2 at s=2,b=7 -> 7.
    Without the budget: A1 M1 [5,8) and B1 M2 [2,6) -> T = 5 (D = 13). So the budget binds (7 > 5)."""
    i = inst("c08", ["M1", "M2"], [("J1", 3, [("A1", {"M1": 3, "M2": 5})]), ("J2", 8, [("B1", {"M2": 4})])])
    return {"instance": i, "original": sched(i, [("A1", "M1", 0), ("B1", "M2", 10)]),
            "outage": {"machine": "M1", "start": 2, "end": 5},
            "expected": {"classification": {"A1": "interrupted", "B1": "unstarted"},
                         "fragments": [{"op": "A1", "machine": "M1", "start": 0, "end": 2}],
                         "repair": {"A1": ("M1", 5), "B1": ("M2", 10)}, "repair_tardiness": 11, "d_max": 5,
                         "optimal_tardiness": 7, "unconstrained_optimal_tardiness": 5, "fallback": False,
                         "final": {"A1": ("M2", 2), "B1": ("M2", 7)}}}


@case
def c09_three_op_bruteforce():
    """|U| = 3 instance for exhaustive verification. Outage M1 [3,8) interrupts A1 (fragment M1 [0,3));
    B1 on healthy M2 is frozen [0,5). Repair: A1 M1 [8,12), A2 M1 [12,14), B2 M2 [5,8): T = 5 + 0, D = 16.
    Hand argument: any A1-on-M1 plan ends J1 >= 14 (T1 >= 5); A1 on M2 at 5 gives T1 >= 4 but then B2 is
    either on M2 after A1 (T2 = 6) or on M1 at [8,11) (T2 = 3) -> >= 7. Optimum = 5 = repair (no improvement)."""
    i = inst("c09", ["M1", "M2"], [("J1", 9, [("A1", {"M1": 4, "M2": 6}), ("A2", {"M1": 2, "M2": 3})]),
                                   ("J2", 8, [("B1", {"M2": 5}), ("B2", {"M2": 3, "M1": 3})])])
    return {"instance": i, "original": sched(i, [("A1", "M1", 0), ("B1", "M2", 0), ("A2", "M1", 4), ("B2", "M2", 5)]),
            "outage": {"machine": "M1", "start": 3, "end": 8},
            "expected": {"classification": {"A1": "interrupted", "B1": "frozen", "A2": "unstarted", "B2": "unstarted"},
                         "fragments": [{"op": "A1", "machine": "M1", "start": 0, "end": 3}],
                         "repair": {"A1": ("M1", 8), "A2": ("M1", 12), "B2": ("M2", 5)}, "repair_tardiness": 5,
                         "d_max": 16, "optimal_tardiness": 5, "fallback": True}}


OUTAGE_CASES = [k for k, c in CASES.items() if c["outage"] is not None]
