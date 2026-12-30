"""Statistics and classification helpers of the development analysis, against independent expected values."""
import math

import pytest

from frs.devstats import T975, classify_original_solve, mean_ci, relative_gap


def _t_cdf_tail(t, df, steps=4000):
    """P(|T| <= t) by Simpson integration of the Student density (independent of the table)."""
    c = math.exp(math.lgamma((df + 1) / 2) - math.lgamma(df / 2)) / math.sqrt(df * math.pi)
    f = lambda x: c * (1 + x * x / df) ** (-(df + 1) / 2)  # noqa: E731
    h = t / steps
    return 2 * h / 3 * (f(0) + f(t) + sum((4 if k % 2 else 2) * f(k * h) for k in range(1, steps)))


@pytest.mark.parametrize("df", range(1, 20))
def test_critical_value_is_correct_to_three_decimals(df):
    assert _t_cdf_tail(T975[df] - 0.00051, df) < 0.95 < _t_cdf_tail(T975[df] + 0.00051, df)


def test_table_covers_every_m2_sample_size():
    assert set(T975) == set(range(1, 20))
    for n in range(2, 21):
        assert mean_ci(list(range(n)), 20)["ci95"] is not None


def test_ci_n0_and_n1_explain_the_missing_interval():
    z, o = mean_ci([], 16), mean_ci([2.5], 16)
    assert (z["n"], z["mean"], z["ci95"], z["estimability"]) == (0, None, None, "not_estimable") and "no valid" in z["note"]
    assert (o["n"], o["mean"], o["ci95"], o["estimability"]) == (1, 2.5, None, "mean_only") and "n = 1" in o["note"]


@pytest.mark.parametrize("xs,mean,half", [
    ([0, 2], 1.0, 12.706),                                   # sd = sqrt 2, h = 12.706 * sqrt2 / sqrt2
    ([1, 2, 3, 4], 2.5, 3.182 * math.sqrt(5 / 3) / 2),
    ([0] * 8 + [1] * 7, 7 / 15, 2.145 * math.sqrt((56 / 15) / 14) / math.sqrt(15)),   # SS = 7 - 49/15 = 56/15
    ([0] * 8 + [1] * 8, 0.5, 2.131 * math.sqrt(4 / 15) / 4),                          # SS = 4
])
def test_ci_hand_values(xs, mean, half):
    r = mean_ci(xs, 16)
    assert r["mean"] == pytest.approx(mean, abs=1e-6) and r["ci95"] == pytest.approx([mean - half, mean + half], abs=2e-6)
    assert r["complete"] is (len(xs) == 16) and (r["complete"] or "conditional on" in r["note"])


def test_ci_zero_variance_is_flagged_and_range_is_enforced():
    r = mean_ci([0.5] * 4, 4)
    assert r["sd"] == 0 and r["ci95"] == [0.5, 0.5] and "zero sample variance" in r["note"]
    with pytest.raises(ValueError):
        mean_ci([0] * 21, 21)


@pytest.mark.parametrize("status,obj,bound,absolute,relative,label", [
    ("OPTIMAL", 7, 7, 0, 0.0, "proven_optimal"),
    ("OPTIMAL", 0, 0, 0, 0.0, "proven_optimal"),
    ("OPTIMAL", 7, 6, None, None, "inconsistent_optimal_with_gap"),
    ("FEASIBLE", 80, 60, 20, 0.25, "gap_available"),
    ("FEASIBLE", 5, 0, 5, 1.0, "gap_available"),
    ("FEASIBLE", 0, 0, 0, 0.0, "gap_available"),
    ("FEASIBLE", 5, 6, None, None, "inconsistent_bound_above_objective"),
    ("FEASIBLE", 5, None, None, None, "missing_bound"),
    ("FEASIBLE", None, 3, None, None, "inconsistent_missing_objective"),
    ("UNKNOWN", None, 3, None, None, "no_incumbent_unknown"),
    ("UNKNOWN", 4, 3, None, None, "inconsistent_incumbent_present"),
    ("INFEASIBLE", None, None, None, None, "no_incumbent_infeasible"),
    ("MODEL_INVALID", None, None, None, None, "no_incumbent_model_invalid"),
    (None, None, None, None, None, "unrecognised_solver_status"),
])
def test_relative_gap(status, obj, bound, absolute, relative, label):
    assert relative_gap(status, obj, bound) == {"absolute": absolute, "relative": relative, "status": label}


@pytest.mark.parametrize("status,det,wall,expected", [
    ("OPTIMAL", 1.6, 3.0, "not_limited"),
    ("FEASIBLE", 2.00001, 6.4, "deterministic_limit"),
    ("FEASIBLE", 1.3686, 10.003, "confirmed_wall_cap"),   # the documented pilot_05 regeneration under load
    ("FEASIBLE", 2.0, 10.0, "suspected_wall_cap"),
    ("FEASIBLE", 1.9, 9.7, "suspected_wall_cap"),
    ("FEASIBLE", 1.0, 4.0, "undetermined"),               # FEASIBLE alone never implies the wall cap
    ("FEASIBLE", None, 10.1, "undetermined"),
    ("UNKNOWN", 1.0, 10.1, "undetermined"),
])
def test_wall_cap_classification(status, det, wall, expected):
    c = classify_original_solve({"status": status, "deterministic_time": det, "deterministic_limit": 2.0,
                                 "solver_wall_time_s": wall, "time_limit_s": 10.0})
    assert c["class"] == expected and c["regeneration_may_differ"] is (expected not in ("not_limited", "deterministic_limit"))
