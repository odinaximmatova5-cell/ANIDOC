"""Power and sample size for the independent two-sample t-test ONLY (equal n, non-central t).

This is the only power model implemented. It must not be applied to ANOVA, rank-based tests, paired designs, etc.
"""
from __future__ import annotations

import math

from scipy import stats as sps

REFERENCES = ["Cohen J. (1988) Statistical Power Analysis for the Behavioral Sciences, 2nd ed. Lawrence Erlbaum."]


def cohens_d(mean1: float, mean2: float, sd: float) -> float | None:
    return None if (sd is None or sd <= 0) else abs(mean1 - mean2) / sd


def ttest_power(d: float, n: int, alpha: float = 0.05, two_sided: bool = True) -> float:
    if d is None or d <= 0 or n < 2:
        return 0.0
    df = 2 * n - 2
    ncp = d * math.sqrt(n / 2.0)
    if two_sided:
        tc = sps.t.ppf(1 - alpha / 2, df)
        return float(1 - sps.nct.cdf(tc, df, ncp) + sps.nct.cdf(-tc, df, ncp))
    tc = sps.t.ppf(1 - alpha, df)
    return float(1 - sps.nct.cdf(tc, df, ncp))


def required_n(d: float, power: float = 0.8, alpha: float = 0.05, two_sided: bool = True) -> int | None:
    if d is None or d <= 0:
        return None
    hi = 2
    while ttest_power(d, hi, alpha, two_sided) < power:
        hi *= 2
        if hi > 2_000_000:
            return None
    lo = max(2, hi // 2)
    while lo < hi:
        mid = (lo + hi) // 2
        if ttest_power(d, mid, alpha, two_sided) >= power:
            hi = mid
        else:
            lo = mid + 1
    return int(lo)


def p_from_summary(mean1: float, mean2: float, sd: float, n: int) -> float | None:
    """Two-sided p of an equal-n two-sample t-test from group means and ONE common SD. For equal n and a common SD the
    Student and Welch statistics coincide (df = 2n-2)."""
    if sd is None or sd <= 0 or n < 2:
        return None
    t = abs(mean1 - mean2) / (sd * math.sqrt(2.0 / n))
    return float(2 * sps.t.sf(t, 2 * n - 2))
