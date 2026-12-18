"""Turning q10/q50/q90 into samples, and transfer-time samples (design.md §7.1). Pure Python (runs in Lambda).

Samples use a fixed rank-1 lattice instead of random numbers: point k of N gets
    u_A = (k + 0.5) / N,  u_D = ((769 k) mod N + 0.5) / N,  u_T = ((1471 k) mod N + 0.5) / N.
That is deterministic (same inputs -> same p_miss, no seeds), spreads the points evenly (lower noise than random
draws), and gives the app and the backtest bit-identical samples. 769 and 1471 are coprime with N = 2000, so each
stream is a permutation of the same N strata.
"""
import math

STREAM = {"A": 1, "D": 769, "T": 1471}


def uniforms(n, stream):
    g = STREAM[stream]
    return [((g * k) % n + 0.5) / n for k in range(n)]


def from_uniform(q10, q50, q90, us, lo=-120.0, hi=1440.0):
    """Piecewise-linear inverse CDF through the quantiles, with a heavier late tail; clipped to [lo, hi]."""
    xs = (0.0, 0.1, 0.5, 0.9, 1.0)
    ys = (q10 - (q50 - q10), q10, q50, q90, q90 + 2 * (q90 - q50))
    out = []
    for u in us:
        k = 0 if u <= 0.1 else 1 if u <= 0.5 else 2 if u <= 0.9 else 3
        y = ys[k] + (ys[k + 1] - ys[k]) * (u - xs[k]) / (xs[k + 1] - xs[k])
        out.append(min(hi, max(lo, y)))
    return out


def transfer_minutes(profile, us, t):
    """Lognormal transfer time: median = median_min x profile multiplier, log-sigma from params; clipped."""
    mu = math.log(t["median_min"] * t["profile_multiplier"][profile])
    lo, hi = t["clip_min"]
    return [min(hi, max(lo, math.exp(mu + t["log_sigma"] * _norm_ppf(u)))) for u in us]


def _norm_ppf(u):
    """Inverse standard normal CDF (Acklam's approximation, |error| < 1.2e-9)."""
    a = (-3.969683028665376e01, 2.209460984245205e02, -2.759285104469687e02, 1.383577518672690e02, -3.066479806614716e01, 2.506628277459239e00)
    b = (-5.447609879822406e01, 1.615858368580409e02, -1.556989798598866e02, 6.680131188771972e01, -1.328068155288572e01)
    c = (-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e00, -2.549732539343734e00, 4.374664141464968e00, 2.938163982698783e00)
    d = (7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e00, 3.754408661907416e00)
    if u < 0.02425:
        q = math.sqrt(-2 * math.log(u))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    if u > 1 - 0.02425:
        return -_norm_ppf(1 - u)
    q = u - 0.5
    r = q * q
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1)
