"""Correction E: strict lexicographic priority of tardiness in the original-schedule objective."""
import random

import pytest
from ortools.sat.python import cp_model

from frs.model import Instance
from frs.solver import original_objective_weight, solve_original
from frs.validator import validate_original

# Hand-derived counterexample to K = H + 1.  H = 3 + 1 + 1 + 1 = 6, |O| = 4.
#   A first : A [0,3) T=0; B1 [3,4), B2 [4,5), B3 [5,6)   -> sum E = 18, T = 0
#   B1 first: B1 [0,1), A [1,4) T=1; B2 [1,2), B3 [2,3)   -> sum E = 10, T = 1
# legacy  K = 7 : 7*0 + 18 = 18  >  7*1 + 10 = 17   -> legacy objective prefers the TARDY schedule
# correct K = 25: 25*0 + 18 = 18 < 25*1 + 10 = 35   -> tardiness strictly first
TRADEOFF = {"name": "lex_counterexample", "machines": ["M1", "M2"], "meta": {}, "jobs": [
    {"id": "A", "due": 3, "ops": [{"id": "A.1", "durations": {"M1": 3}}]},
    {"id": "B", "due": 100, "ops": [{"id": "B.1", "durations": {"M1": 1}},
                                    {"id": "B.2", "durations": {"M2": 1}},
                                    {"id": "B.3", "durations": {"M2": 1}}]},
]}


def _tardiness(inst_d, out):
    v = validate_original(inst_d, {"assignments": out["assignments"]})
    assert v["valid"], v["errors"]
    return v["metrics"]["total_tardiness"]


def test_weight_formula():
    w = original_objective_weight(Instance.from_dict(TRADEOFF))
    assert (w["H"], w["n_ops"], w["K"]) == (6, 4, 25)
    assert original_objective_weight(Instance.from_dict(TRADEOFF), "legacy_h_plus_1")["K"] == 7


def test_legacy_weight_trades_tardiness_for_compactness():
    """Documents the Milestone 1 defect on a concrete instance (optimum proven)."""
    out = solve_original(Instance.from_dict(TRADEOFF), time_limit=5.0, seed=1, objective="legacy_h_plus_1")
    assert out["status"] == "OPTIMAL" and out["objective"] == 17
    assert _tardiness(TRADEOFF, out) == 1


def test_lexicographic_weight_puts_tardiness_first():
    out = solve_original(Instance.from_dict(TRADEOFF), time_limit=5.0, seed=1)
    assert out["status"] == "OPTIMAL" and out["objective"] == 18 and out["objective_mode"] == "lexicographic"
    assert _tardiness(TRADEOFF, out) == 0 and out["total_tardiness"] == 0
    assert out["tardiness_weight_K"] == 25


def test_objective_bound_guard_rejects_inexact_range():
    huge = {"name": "huge", "machines": ["M1"], "meta": {}, "jobs": [
        {"id": "J1", "due": 1, "ops": [{"id": "J1.1", "durations": {"M1": 10 ** 8}}]}]}
    with pytest.raises(ValueError, match="2\\*\\*53"):
        original_objective_weight(Instance.from_dict(huge))


def test_stress_configuration_is_within_exact_range():
    """Largest configuration used anywhere (24 x 5, durations <= 30) stays far below 2**53."""
    jobs = [{"id": f"J{j}", "due": 1, "ops": [{"id": f"J{j}.{k}", "durations": {"M1": 30, "M2": 30}} for k in range(5)]}
            for j in range(24)]
    w = original_objective_weight(Instance.from_dict({"name": "s", "machines": ["M1", "M2"], "meta": {}, "jobs": jobs}))
    assert w["objective_upper_bound"] < 2 ** 53 // 1000


def _min_tardiness_only(inst: Instance) -> int:
    """Independent single-objective model: minimise total tardiness only."""
    ops = inst.operations
    H = sum(max(o.durations.values()) for o in ops)
    m = cp_model.CpModel()
    s, e, per = {}, {}, {}
    for o in ops:
        s[o.id], e[o.id] = m.new_int_var(0, H, ""), m.new_int_var(0, H, "")
        lits = []
        for mach, d in o.durations.items():
            b = m.new_bool_var("")
            per.setdefault(mach, []).append(m.new_optional_fixed_size_interval_var(s[o.id], d, b, ""))
            m.add(e[o.id] == s[o.id] + d).only_enforce_if(b)
            lits.append(b)
        m.add_exactly_one(lits)
    for iv in per.values():
        m.add_no_overlap(iv)
    T = []
    for j in inst.jobs:
        for a, b in zip(j.ops, j.ops[1:]):
            m.add(s[b.id] >= e[a.id])
        t = m.new_int_var(0, H, "")
        m.add(t >= e[j.ops[-1].id] - j.due)
        T.append(t)
    m.minimize(sum(T))
    sv = cp_model.CpSolver()
    sv.parameters.num_workers = 1
    sv.parameters.max_time_in_seconds = 10
    assert sv.solve(m) == cp_model.OPTIMAL
    return int(sv.objective_value)


@pytest.mark.parametrize("seed", range(6))
def test_lexicographic_tardiness_equals_tardiness_only_optimum(seed):
    rng = random.Random(1000 + seed)
    machines = ["M1", "M2", "M3"]
    jobs = []
    for j in range(4):
        ops = [{"id": f"J{j}.{k}", "durations": {m: rng.randint(1, 6) for m in rng.sample(machines, rng.randint(1, 2))}}
               for k in range(3)]
        jobs.append({"id": f"J{j}", "due": rng.randint(4, 14), "ops": ops})
    d = {"name": f"r{seed}", "machines": machines, "meta": {}, "jobs": jobs}
    inst = Instance.from_dict(d)
    out = solve_original(inst, time_limit=10.0, seed=1)
    assert out["status"] == "OPTIMAL"
    assert _tardiness(d, out) == _min_tardiness_only(inst)
