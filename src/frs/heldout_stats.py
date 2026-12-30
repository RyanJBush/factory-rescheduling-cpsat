"""Statistics of the Milestone 3 pre-registration (docs/M3_HELD_OUT_EVALUATION_PLAN.md, sections 9 and 10).

Pure functions on scenario-level paired improvements. The t quantile is computed (regularised incomplete beta function,
bisection), so any sample size and fractional degrees of freedom are supported. devstats.py, limited to n <= 20, stays
as it is for Milestone 2. tests/test_heldout_stats.py checks everything against separate reference calculations.
"""
from __future__ import annotations

import math
import statistics

import numpy as np

CONFIDENCE = 0.95
MIN_MEAN = 1.0   # criterion 1: mean improvement >= 1 simulated minute per job
MIN_LOWER = 0.0  # criterion 2: lower end of the 95% interval > 0


# ---- Student t ---------------------------------------------------------------------------------------------
def _betacf(a: float, b: float, x: float) -> float:
    """Continued fraction of the incomplete beta function (modified Lentz)."""
    tiny = 1e-300
    c, d = 1.0, 1.0 - (a + b) * x / (a + 1.0)
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 10_000):
        for num in (m * (b - m) * x / ((a + 2 * m - 1) * (a + 2 * m)), -(a + m) * (a + b + m) * x / ((a + 2 * m) * (a + 2 * m + 1))):
            d = 1.0 + num * d
            d = 1.0 / (d if abs(d) > tiny else tiny)
            c = 1.0 + num / c
            c = c if abs(c) > tiny else tiny
            h *= d * c
        if abs(d * c - 1.0) < 1e-15:
            return h
    raise ArithmeticError("incomplete beta function did not converge")


def _betainc(a: float, b: float, x: float) -> float:
    if x <= 0.0 or x >= 1.0:
        return 0.0 if x <= 0.0 else 1.0
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x))
    return front * _betacf(a, b, x) / a if x < (a + 1.0) / (a + b + 2.0) else 1.0 - front * _betacf(b, a, 1.0 - x) / b


def t_two_sided_tail(t: float, df: float) -> float:
    """P(|T| > t) for Student's t with df > 0."""
    return _betainc(df / 2.0, 0.5, df / (df + t * t))


def t_critical(df: float, confidence: float = CONFIDENCE) -> float:
    if not (df > 0 and math.isfinite(df)):
        raise ValueError(f"degrees of freedom must be positive and finite, got {df}")
    lo, hi = 0.0, 1.0
    while t_two_sided_tail(hi, df) > 1.0 - confidence:
        hi *= 2.0
    for _ in range(200):
        mid = (lo + hi) / 2.0
        lo, hi = (mid, hi) if t_two_sided_tail(mid, df) > 1.0 - confidence else (lo, mid)
    return (lo + hi) / 2.0


# ---- intervals ---------------------------------------------------------------------------------------------
def pooled_interval(xs: list, n_planned: int) -> dict:
    """Primary method: mean and two-sided 95% Student t-interval. Values are not rounded."""
    n = len(xs)
    out = {"method": "pooled Student t", "n": n, "n_planned": n_planned, "complete": n == n_planned, "mean": None, "sd": None,
           "se": None, "df": None, "t_critical": None, "ci95": None, "estimability": "not_estimable", "note": None}
    if n == 0:
        out["note"] = "no valid paired observations"
        return out
    out["mean"] = m = math.fsum(xs) / n
    if n == 1:
        out.update(estimability="mean_only", note="n = 1: no sample SD and no interval")
        return out
    sd = statistics.stdev(xs)
    se, t = sd / math.sqrt(n), t_critical(n - 1)
    notes = (["zero sample variance: the interval collapses to the mean and does not express real certainty"] if sd == 0 else []) + (
        [f"conditional on {n} valid pairs of {n_planned} planned; missing pairs are not assumed to be zero"] if n != n_planned else [])
    out.update(sd=sd, se=se, df=n - 1, t_critical=t, ci95=[m - t * se, m + t * se], estimability="estimable", note="; ".join(notes) or None)
    return out


def stratified_interval(strata: dict, n_strata: int) -> dict:
    """Equal weights W_h = 1 / n_strata, SE^2 = sum W_h^2 s_h^2 / n_h, Welch-Satterthwaite degrees of freedom.

    ``strata``: {configuration_index: [improvements]}. A configuration without observations makes the equally weighted
    mean undefined; one with a single observation makes the standard error undefined. Nothing is imputed.
    """
    empty = sorted(h for h in range(n_strata) if not strata.get(h))
    single = sorted(h for h in range(n_strata) if len(strata.get(h) or []) == 1)
    out = {"method": "configuration-stratified, Welch-Satterthwaite", "n_strata": n_strata, "configurations_without_data": empty,
           "configurations_with_one_observation": single, "configurations_with_zero_variance": [], "mean": None, "se": None, "df": None,
           "t_critical": None, "ci95": None, "estimability": "not_estimable", "note": None}
    if set(strata) - set(range(n_strata)):
        raise ValueError("unknown configuration index")
    if empty:
        out["note"] = "at least one configuration has no valid pair: the equally weighted mean is undefined"
        return out
    w = 1.0 / n_strata
    out["mean"] = m = math.fsum(math.fsum(strata[h]) / len(strata[h]) for h in range(n_strata)) * w
    if single:
        out.update(estimability="mean_only", note="at least one configuration has a single valid pair: its variance is undefined")
        return out
    var = {h: statistics.variance(strata[h]) for h in range(n_strata)}
    g = {h: w * w * var[h] / len(strata[h]) for h in var}
    out["configurations_with_zero_variance"] = [h for h in g if var[h] == 0]
    total = math.fsum(g.values())
    if total == 0:
        out.update(se=0.0, ci95=[m, m], estimability="degenerate", note="zero variance in every configuration: no usable uncertainty estimate")
        return out
    df = total ** 2 / math.fsum(v * v / (len(strata[h]) - 1) for h, v in g.items())
    t, se = t_critical(df), math.sqrt(total)
    out.update(se=se, df=df, t_critical=t, ci95=[m - t * se, m + t * se], estimability="estimable",
               note="configurations with zero variance contribute nothing to the standard error" if out["configurations_with_zero_variance"] else None)
    return out


def bootstrap_interval(strata: dict, n_strata: int, *, draws: int, seed: int) -> dict:
    """Percentile interval: resampling with replacement inside each configuration, then the equally weighted mean."""
    empty = sorted(h for h in range(n_strata) if not strata.get(h))
    out = {"method": "stratified percentile bootstrap", "draws": draws, "seed": seed, "configurations_without_data": empty,
           "mean": None, "ci95": None, "bootstrap_se": None, "estimability": "not_estimable",
           "note": "few observations per configuration: the percentile interval tends to be too narrow; sensitivity analysis only"}
    if empty:
        out["note"] = "at least one configuration has no valid pair: the equally weighted mean is undefined"
        return out
    rng = np.random.default_rng(seed)
    total = np.zeros(draws)
    for h in range(n_strata):
        x = np.asarray(strata[h], dtype=float)
        total += x[rng.integers(0, len(x), size=(draws, len(x)))].mean(axis=1)
    means = total / n_strata
    lo, hi = np.quantile(means, [0.025, 0.975])  # linear interpolation
    out.update(mean=math.fsum(math.fsum(strata[h]) / len(strata[h]) for h in range(n_strata)) / n_strata, ci95=[float(lo), float(hi)],
               bootstrap_se=float(means.std(ddof=1)), estimability="estimable")
    return out


# ---- description, exclusions and verdict ---------------------------------------------------------------------
def describe(xs: list) -> dict:
    n, total = len(xs), math.fsum(xs)
    top = sorted(xs, reverse=True)
    q = statistics.quantiles(xs, n=4, method="inclusive") if n >= 2 else [None] * 3
    return {"n": n, "mean": total / n if n else None, "median": statistics.median(xs) if n else None,
            "sd": statistics.stdev(xs) if n >= 2 else None, "q1": q[0], "q3": q[2], "iqr": q[2] - q[0] if n >= 2 else None,
            "min": min(xs, default=None), "max": max(xs, default=None),
            "n_improved": sum(x > 0 for x in xs), "share_improved": sum(x > 0 for x in xs) / n if n else None,
            "n_tied": sum(x == 0 for x in xs), "share_tied": sum(x == 0 for x in xs) / n if n else None,
            "n_at_least_one_minute_per_job": sum(x >= 1 for x in xs), "share_at_least_one_minute_per_job": sum(x >= 1 for x in xs) / n if n else None,
            "share_of_total_gain_largest_1": top[0] / total if total else None,
            "share_of_total_gain_largest_3": math.fsum(top[:3]) / total if total else None}


def largest_gains(rows: list, m: int) -> list:
    """The m rows with the largest improvement; ties are broken by the smaller k."""
    return sorted(rows, key=lambda r: (-r["improvement"], r["k"]))[:m]


def criterion(primary: dict, *, evidence_ok: bool) -> dict:
    """Pre-registered decision. Anything but a complete, clean set of valid pairs is indeterminate."""
    ci = primary["ci95"]
    mean_ok = None if primary["mean"] is None else primary["mean"] >= MIN_MEAN
    low_ok = None if ci is None else ci[0] > MIN_LOWER
    if not (evidence_ok and primary["complete"] and ci is not None):
        verdict = "indeterminate_pending_review"
    else:
        verdict = "met" if mean_ok and low_ok else "not_met"
    return {"verdict": verdict, "criterion_1_mean_at_least_1": mean_ok, "criterion_2_lower_end_above_0": low_ok,
            "n_valid_pairs": primary["n"], "n_planned": primary["n_planned"], "evidence_ok": evidence_ok,
            "supplementary_lower_end_at_least_1": None if ci is None else ci[0] >= MIN_MEAN}
