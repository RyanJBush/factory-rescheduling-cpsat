"""Baseline A (right-shift) properties and Baseline B (EDD dispatch) hand-derived and property tests."""
import pytest

from frs.dispatch import edd_dispatch
from frs.model import Instance
from frs.outage import classify
from frs.repair import right_shift
from frs.validator import validate_revised

from handcrafted import inst, sched
from randcase import random_case

# ---------------------------------------------------------------------------------------------------
# Hand-derived scenario B1 (machines M1, M2; outage M1 [2, 6)):
#   J1 due 12: J1.1 {M1:4}, J1.2 {M2:2};  J2 due 9: J2.1 {M2:4};  J3 due 7: J3.1 {M1:2, M2:2}
#   original: J1.1 M1[0,4) (interrupted), J2.1 M2[1,5) (frozen), J3.1 M1[4,6), J1.2 M2[5,7)
# Baseline B: avail M1 = t_r = 6 (exclusive-eligibility restart), avail M2 = frozen end 5.
#   step 1 ready {J1.1: M1 est 6 ect 10; J3.1: M2 est 5 ect 7 (alt machine beats M1 ect 8)}; C* = 7;
#          both in window; EDD picks J3 (due 7)            -> J3.1 M2 [5,7)
#   step 2 J1.1 M1 [6,10);  step 3 J1.2 M2 [10,12)         -> T_B = 0, D_B = 6 + 1 + 5 = 12
# Baseline A: J1.1 M1 [6,10); J3.1 M1 [10,12) (T 5); J1.2 M2 [10,12) -> T_A = 5, D_A = 6 + 6 + 5 = 17
B1 = inst("b1", ["M1", "M2"], [("J1", 12, [("J1.1", {"M1": 4}), ("J1.2", {"M2": 2})]),
                               ("J2", 9, [("J2.1", {"M2": 4})]),
                               ("J3", 7, [("J3.1", {"M1": 2, "M2": 2})])])
B1_ORIG = sched(B1, [("J1.1", "M1", 0), ("J2.1", "M2", 1), ("J3.1", "M1", 4), ("J1.2", "M2", 5)])
B1_OUT = {"machine": "M1", "start": 2, "end": 6}


def _rescheduled(s):
    return {e["op"]: (e["machine"], e["start"]) for e in s["executions"] if e["status"] == "rescheduled"}


def _ctx(i, o, out):
    return classify(Instance.from_dict(i), o, out)


def test_b1_dispatch_matches_hand_derivation():
    trace = []
    b = edd_dispatch(_ctx(B1, B1_ORIG, B1_OUT), trace)
    assert _rescheduled(b) == {"J3.1": ("M2", 5), "J1.1": ("M1", 6), "J1.2": ("M2", 10)}
    assert [t["op"] for t in trace] == ["J3.1", "J1.1", "J1.2"] and trace[0]["c_star"] == 7 and trace[0]["conflict"] == 2
    v = validate_revised(B1, B1_ORIG, B1_OUT, b)
    assert v["valid"] and v["metrics"]["total_tardiness"] == 0 and v["metrics"]["stability"] == 12
    assert b["fragments"] == [{"op": "J1.1", "machine": "M1", "start": 0, "end": 2}]
    frozen = next(e for e in b["executions"] if e["op"] == "J2.1")
    assert (frozen["machine"], frozen["start"], frozen["end"], frozen["status"]) == ("M2", 1, 5, "frozen")


def test_b1_right_shift_matches_hand_derivation():
    a = right_shift(_ctx(B1, B1_ORIG, B1_OUT))
    assert _rescheduled(a) == {"J1.1": ("M1", 6), "J3.1": ("M1", 10), "J1.2": ("M2", 10)}
    v = validate_revised(B1, B1_ORIG, B1_OUT, a)
    assert v["valid"] and v["metrics"]["total_tardiness"] == 5 and v["metrics"]["stability"] == 17


def _two_competing(due1, due2):
    i = inst("edd", ["M1", "M2"], [("J1", due1, [("J1.1", {"M2": 3})]), ("J2", due2, [("J2.1", {"M2": 3})]),
                                   ("J0", 99, [("J0.1", {"M1": 1})])])
    o = sched(i, [("J0.1", "M1", 0), ("J1.1", "M2", 2), ("J2.1", "M2", 5)])
    return i, o, {"machine": "M1", "start": 2, "end": 4}


def test_edd_priority_beats_job_index():
    i, o, out = _two_competing(10, 5)
    assert _rescheduled(edd_dispatch(_ctx(i, o, out))) == {"J2.1": ("M2", 2), "J1.1": ("M2", 5)}


def test_equal_due_dates_tie_broken_by_job_index():
    i, o, out = _two_competing(10, 10)
    assert _rescheduled(edd_dispatch(_ctx(i, o, out))) == {"J1.1": ("M2", 2), "J2.1": ("M2", 5)}


def test_downtime_boundary_start_exactly_at_recovery():
    i = inst("bd", ["M1"], [("J1", 20, [("J1.1", {"M1": 3})])])
    o = sched(i, [("J1.1", "M1", 1)])
    out = {"machine": "M1", "start": 1, "end": 7}
    b = edd_dispatch(_ctx(i, o, out))
    assert _rescheduled(b) == {"J1.1": ("M1", 7)}
    assert validate_revised(i, o, out, b)["valid"]


def test_dispatch_never_uses_machine_before_frozen_end():
    i = inst("fz", ["M1", "M2"], [("J1", 30, [("J1.1", {"M2": 8})]), ("J2", 1, [("J2.1", {"M2": 2})]),
                                  ("J3", 30, [("J3.1", {"M1": 5})])])
    o = sched(i, [("J1.1", "M2", 0), ("J3.1", "M1", 0), ("J2.1", "M2", 8)])
    out = {"machine": "M1", "start": 3, "end": 5}  # J1.1 frozen on healthy M2 until 8
    b = edd_dispatch(_ctx(i, o, out))
    assert _rescheduled(b)["J2.1"] == ("M2", 8)
    assert validate_revised(i, o, out, b)["valid"]


@pytest.mark.parametrize("seed", range(60))
def test_property_both_baselines_valid_and_dispatch_deterministic(seed):
    size = [(4, 3, 3), (6, 4, 4), (8, 3, 4)][seed % 3]
    i, o, out = random_case(seed, *size)
    ctx = _ctx(i, o, out)
    a, b1, b2 = right_shift(ctx), edd_dispatch(ctx), edd_dispatch(_ctx(i, o, out))
    assert b1 == b2  # deterministic repeatability
    va, vb = validate_revised(i, o, out, a), validate_revised(i, o, out, b1)
    assert va["valid"], va["errors"]
    assert vb["valid"], vb["errors"]
    # Baseline A invariants: original machine, never earlier than original, per-machine order preserved
    orig = {r["op"]: r for r in o["assignments"]}
    ra = _rescheduled(a)
    for op, (m, s) in ra.items():
        assert m == orig[op]["machine"] and s >= orig[op]["start"]
    for m in i["machines"]:
        seq_orig = [r["op"] for r in sorted(o["assignments"], key=lambda r: r["start"]) if r["machine"] == m and r["op"] in ra]
        seq_rep = [op for op, _ in sorted(((op, s) for op, (mm, s) in ra.items() if mm == m), key=lambda t: t[1])]
        assert seq_orig == seq_rep
    # Baseline B: every rescheduled op on an eligible machine at or after t_o
    dur = {op["id"]: op["durations"] for j in i["jobs"] for op in j["ops"]}
    for op, (m, s) in _rescheduled(b1).items():
        assert m in dur[op] and s >= out["start"]
