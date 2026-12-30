"""Held-out statistics against separate reference calculations. Made-up numbers only; no scenario is involved."""
import math
import random
import statistics

import numpy as np
import pytest

from frs import heldout_stats as st
from frs.devstats import T975, mean_ci


def _tail_by_integration(t, df, n=20_000):
    """P(|T| > t) by Simpson's rule after x = sqrt(df) tan(u); density proportional to cos(u)^(df-1)."""
    def area(a, b):
        h = (b - a) / n
        f = [math.cos(a + i * h) ** (df - 1) for i in range(n + 1)]
        return h / 3 * (f[0] + f[-1] + 4 * sum(f[1:-1:2]) + 2 * sum(f[2:-1:2]))
    u = math.atan(t / math.sqrt(df))
    return area(u, math.pi / 2 - 1e-12) / area(0.0, math.pi / 2 - 1e-12)


@pytest.mark.parametrize("df", [1, 2, 3, 7, 15, 31, 47, 79, 94, 95, 2.5, 12.7, 61.3])
def test_critical_value_against_numerical_integration(df):
    assert _tail_by_integration(st.t_critical(df), df) == pytest.approx(0.05, abs=1e-7)


def test_critical_value_against_tables_and_closed_forms():
    assert all(round(st.t_critical(df), 3) == pytest.approx(t, abs=1e-9) for df, t in T975.items())
    published = {20: 2.086, 25: 2.060, 30: 2.042, 40: 2.021, 60: 2.000, 80: 1.990, 95: 1.985, 100: 1.984, 120: 1.980}  # standard t tables
    assert all(round(st.t_critical(df), 3) == t for df, t in published.items())
    assert st.t_critical(1) == pytest.approx(math.tan(math.pi * 0.475), rel=1e-12)  # df = 1 and df = 2 have closed forms
    assert st.t_critical(2) == pytest.approx(0.95 * math.sqrt(2 / (1 - 0.95 ** 2)), rel=1e-12)
    assert st.t_critical(1e7) == pytest.approx(statistics.NormalDist().inv_cdf(0.975), abs=1e-6)
    grid = [st.t_critical(d) for d in range(1, 96)]
    assert all(a > b for a, b in zip(grid, grid[1:]))
    for bad in (0, -1, math.nan, math.inf):
        with pytest.raises(ValueError):
            st.t_critical(bad)


@pytest.mark.parametrize("n", [2, 5, 16, 20, 21, 57, 95, 96])
def test_pooled_interval_for_every_size(n):
    rng = random.Random(n)
    xs = [rng.expovariate(0.2) for _ in range(n)]
    assert np.std(xs) > 0
    r = st.pooled_interval(xs, 96)
    m, half = np.mean(xs), st.t_critical(n - 1) * np.std(xs, ddof=1) / math.sqrt(n)
    assert r["ci95"] == pytest.approx([m - half, m + half], rel=1e-12) and r["df"] == n - 1
    assert r["complete"] is (n == 96) and ("conditional" in (r["note"] or "")) is (n != 96)
    if n <= 20:
        assert r["ci95"] == pytest.approx(mean_ci(xs, n)["ci95"], rel=1e-3)  # Milestone 2 routine, 3-decimal table


def test_pooled_interval_without_enough_or_varying_data():
    assert st.pooled_interval([], 96)["mean"] is None and st.pooled_interval([], 96)["estimability"] == "not_estimable"
    one = st.pooled_interval([3.0], 96)
    assert (one["mean"], one["ci95"], one["estimability"]) == (3.0, None, "mean_only")
    flat = st.pooled_interval([2.0] * 96, 96)
    assert flat["ci95"] == [2.0, 2.0] and "zero sample variance" in flat["note"]


def _strata(seed=1, m=16, size=6):
    rng = random.Random(seed)
    return {h: [rng.gauss(h, 1 + h / 4) for _ in range(size)] for h in range(m)}


def test_stratified_interval_against_matrix_reference():
    s = _strata()
    s[3], s[9] = s[3][:4], s[9][:2]  # unequal sizes
    r = st.stratified_interval(s, 16)
    v = np.array([np.var(s[h], ddof=1) / len(s[h]) for h in range(16)]) / 256
    df = v.sum() ** 2 / (v ** 2 / (np.array([len(s[h]) for h in range(16)]) - 1)).sum()
    assert r["mean"] == pytest.approx(np.mean([np.mean(s[h]) for h in range(16)]))
    assert r["se"] == pytest.approx(math.sqrt(v.sum())) and r["df"] == pytest.approx(df)
    assert r["ci95"][1] - r["mean"] == pytest.approx(st.t_critical(df) * math.sqrt(v.sum()))
    two = st.stratified_interval({0: [1.0, 3.0, 5.0], 1: [2.0, 2.5]}, 2)  # by hand: SE^2 = (4/3 + 0.0625)/... with W = 1/2
    assert two["se"] ** 2 == pytest.approx((4 / 3 + 0.125 / 2) / 4)


def test_stratified_equals_pooled_mean_when_complete_and_is_narrower_when_configurations_differ():
    s = _strata()
    pooled = st.pooled_interval([x for v in s.values() for x in v], 96)
    strat = st.stratified_interval(s, 16)
    assert strat["mean"] == pytest.approx(pooled["mean"]) and strat["se"] < pooled["se"]


def test_stratified_special_cases():
    s = _strata()
    zero = st.stratified_interval({**s, 2: [5.0] * 6}, 16)
    assert zero["configurations_with_zero_variance"] == [2] and zero["estimability"] == "estimable" and zero["note"]
    flat = st.stratified_interval({h: [float(h)] * 6 for h in range(16)}, 16)
    assert flat["estimability"] == "degenerate" and flat["se"] == 0 and flat["df"] is None
    single = st.stratified_interval({**s, 2: [5.0]}, 16)
    assert single["mean"] is not None and single["ci95"] is None and single["configurations_with_one_observation"] == [2]
    for gap in ({h: v for h, v in s.items() if h != 2}, {**s, 2: []}):
        r = st.stratified_interval(gap, 16)
        assert (r["mean"], r["ci95"], r["configurations_without_data"]) == (None, None, [2])
    with pytest.raises(ValueError):
        st.stratified_interval({**s, 16: [1.0]}, 16)


def test_bootstrap_is_reproducible_stratified_and_agrees_with_reference():
    s = _strata()
    a, b = (st.bootstrap_interval(s, 16, draws=20_000, seed=5) for _ in range(2))
    assert a == b and a != st.bootstrap_interval(s, 16, draws=20_000, seed=6)
    exact_se = math.sqrt(sum(np.var(v) / len(v) for v in s.values())) / 16  # plug-in variance (divisor n)
    assert a["bootstrap_se"] == pytest.approx(exact_se, rel=0.02)
    z = statistics.NormalDist().inv_cdf(0.975)
    assert a["ci95"] == pytest.approx([a["mean"] - z * exact_se, a["mean"] + z * exact_se], abs=0.05 * exact_se * z * 2)
    rng = random.Random(9)  # second implementation, plain Python
    means = sorted(sum(sum(rng.choices(v, k=len(v))) / len(v) for v in s.values()) / 16 for _ in range(4000))
    assert a["ci95"] == pytest.approx([means[100], means[3899]], abs=0.25 * exact_se)
    # differences between configurations alone must not create any spread
    assert st.bootstrap_interval({h: [h * 100.0] * 6 for h in range(16)}, 16, draws=100, seed=1)["ci95"] == [750.0, 750.0]
    assert st.bootstrap_interval({0: [1.0]}, 2, draws=10, seed=1)["ci95"] is None


def test_describe_and_largest_gains():
    d = st.describe([0.0, 0.0, 1.0, 2.0, 7.0])
    assert (d["mean"], d["median"], d["min"], d["max"], d["n_improved"], d["n_tied"], d["n_at_least_one_minute_per_job"]) == (2, 1, 0, 7, 3, 2, 3)
    assert (d["q1"], d["q3"], d["iqr"]) == (0, 2, 2) == tuple(np.percentile([0, 0, 1, 2, 7], [25, 75])) + (2,)
    assert d["share_of_total_gain_largest_1"] == 0.7 and d["share_of_total_gain_largest_3"] == 1.0 and d["share_improved"] == 0.6
    assert st.describe([0.0, 0.0])["share_of_total_gain_largest_1"] is None and st.describe([])["n"] == 0
    rows = [{"k": k, "improvement": v} for k, v in ((5, 4.0), (2, 4.0), (9, 4.0), (1, 3.0), (7, 9.0))]
    assert [r["k"] for r in st.largest_gains(rows, 3)] == [7, 2, 5] == [r["k"] for r in st.largest_gains(rows[::-1], 3)]


@pytest.mark.parametrize("mean,low,n,ok,want", [
    (1.0, 0.001, 96, True, "met"), (5.0, 2.0, 96, True, "met"), (0.999, 0.5, 96, True, "not_met"), (3.0, 0.0, 96, True, "not_met"),
    (3.0, -0.1, 96, True, "not_met"), (0.0, 0.0, 96, True, "not_met"), (5.0, 2.0, 95, True, "indeterminate_pending_review"),
    (0.1, -1.0, 95, True, "indeterminate_pending_review"), (5.0, 2.0, 96, False, "indeterminate_pending_review")])
def test_criterion(mean, low, n, ok, want):
    p = {"mean": mean, "ci95": [low, 2 * mean - low], "n": n, "n_planned": 96, "complete": n == 96}
    c = st.criterion(p, evidence_ok=ok)
    assert c["verdict"] == want and c["supplementary_lower_end_at_least_1"] is (low >= 1)


def test_criterion_without_interval():
    c = st.criterion(st.pooled_interval([], 96), evidence_ok=True)
    assert c["verdict"] == "indeterminate_pending_review" and c["criterion_1_mean_at_least_1"] is None
