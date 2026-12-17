"""Delay and transfer time distributions + hard-fact adjustments (§1.2)."""

from __future__ import annotations

import math
import random
from typing import Any, Literal

from fogmode.features import compute_silence_ratio
from fogmode.params import load_params
from fogmode.types import FeedStatus, StationMeta, TrainSchedule, TrainState, TransferProfile

# Standard normal quantiles at [0.05, 0.25, 0.50, 0.75, 0.95]
_Z_LEVELS = (-1.6448536269514722, -0.6744897501960817, 0.0, 0.6744897501960817, 1.6448536269514722)


def _interp_change(table: list, run_sec: float) -> list[float]:
    """Linear interpolation over [[run_sec, [q05..q95]], ...] anchors (sorted), clamped at the ends."""
    if run_sec <= table[0][0]:
        return [float(x) for x in table[0][1]]
    for (r0, q0), (r1, q1) in zip(table, table[1:]):
        if run_sec <= r1:
            f = (run_sec - r0) / (r1 - r0)
            return [a + f * (b - a) for a, b in zip(q0, q1)]
    return [float(x) for x in table[-1][1]]


def baseline_quantiles(
    delay_obs_sec: float,
    run_remaining_sec: float,
    obs_age_sec: float,
    has_obs: bool,
    params: dict[str, Any] | None = None,
) -> list[float]:
    """Return [q05, q25, q50, q75, q95] delay quantiles in seconds."""
    cfg = (params or load_params())["delay_baseline"]
    if not has_obs:
        return [float(x) for x in cfg["prior_quantiles_sec"]]

    # Fitted corridor (train/fit_baseline.py): empirical delay-change quantiles vs remaining run time,
    # widened by report age. Split-normal below is the no-data fallback for a new corridor.
    table = cfg.get("change_quantiles_by_run_sec")
    if table:
        change = _interp_change(table, max(0.0, run_remaining_sec))
        sigma_age = math.sqrt(float(cfg["sigma0_sec"]) ** 2 + float(cfg["k_age"]) * max(0.0, obs_age_sec))
        early = float(cfg["early_ratio"])
        return [delay_obs_sec + c + z * sigma_age * (early if z < 0 else 1.0) for c, z in zip(change, _Z_LEVELS)]

    sigma_late = math.sqrt(
        float(cfg["sigma0_sec"]) ** 2
        + float(cfg["k_run"]) * max(0.0, run_remaining_sec)
        + float(cfg["k_age"]) * max(0.0, obs_age_sec)
    )
    sigma_early = float(cfg["early_ratio"]) * sigma_late
    qs = []
    for z in _Z_LEVELS:
        sigma = sigma_early if z < 0 else sigma_late
        qs.append(delay_obs_sec + z * sigma)
    return qs


def sample_quantile_piecewise(quantiles: list[float], n: int, rng: random.Random) -> list[float]:
    """Sample n draws from linear interpolation across [q05, q25, q50, q75, q95] (§1.2)."""
    q05, q25, q50, q75, q95 = quantiles
    xs = [0.0, 0.05, 0.25, 0.50, 0.75, 0.95, 1.0]
    ys = [
        q05 - (q25 - q05),
        q05,
        q25,
        q50,
        q75,
        q95,
        q95 + 2.0 * (q95 - q75),
    ]
    out: list[float] = []
    for _ in range(n):
        u = rng.random()
        # Locate segment
        val = ys[-1]
        for idx in range(len(xs) - 1):
            if u <= xs[idx + 1]:
                span = xs[idx + 1] - xs[idx]
                frac = (u - xs[idx]) / span if span > 0 else 0.0
                val = ys[idx] + frac * (ys[idx + 1] - ys[idx])
                break
        out.append(val)
    return out


def sample_stop_times(
    state: TrainState,
    sched: TrainSchedule,
    target_seq: int,
    target_kind: Literal["ARR", "DEP"],
    as_of_ts: int,
    feed_status: FeedStatus,
    raw_quantiles: list[float],
    n: int,
    rng: random.Random,
    params: dict[str, Any] | None = None,
) -> tuple[list[float], bool]:
    """Convert predicted delay quantiles into absolute timestamp samples with hard facts (§1.2).

    Returns (samples_ts, is_fixed_rule_outcome).
    """
    p = params or load_params()
    risk_cfg = p["risk"]
    base_cfg = p["delay_baseline"]

    stop = sched.stop_by_seq(target_seq)
    if stop is None:
        raise ValueError(f"Missing stop seq={target_seq} on {sched.train_key}")

    sched_ts = stop.dep_ts if target_kind == "DEP" else stop.arr_ts
    actual_map = state.actual_dep_ts if target_kind == "DEP" else state.actual_arr_ts

    # Hard fact: actual time at target is known
    if target_seq in actual_map:
        t_val = float(actual_map[target_seq])
        return [t_val] * n, True

    # Draw from delay quantiles and enforce arrival/departure bounds
    raw_delays = sample_quantile_piecewise(raw_quantiles, n, rng)
    min_delay = 0.0 if target_kind == "DEP" else float(base_cfg["min_delay_sec"])
    times = [sched_ts + max(min_delay, d) for d in raw_delays]

    # Hard fact: train has passed target_seq, actual time unknown -> <= observed_ts
    if state.last_passed_seq >= target_seq and state.observed_ts > 0:
        cap_ts = float(state.observed_ts)
        times = [min(t, cap_ts) for t in times]
        return times, False

    # Hard fact: no report at target yet, feed OK and train reports normally -> >= as_of - 60s
    silence_ratio = compute_silence_ratio(state, as_of_ts)
    if (
        feed_status == "OK"
        and state.observed_ts > 0
        and silence_ratio <= float(risk_cfg["silence_ratio_trust_max"])
    ):
        cutoff = float(as_of_ts - int(risk_cfg["report_lag_allow_sec"]))
        remaining = [t for t in times if t >= cutoff]
        if len(remaining) < max(1, int(0.01 * n)):
            tail_mean = float(risk_cfg["overdue_tail_mean_sec"])
            return [cutoff + rng.expovariate(1.0 / tail_mean) for _ in range(n)], False
        # Resample surviving draws uniformly to keep sample size n
        return [remaining[i % len(remaining)] for i in range(n)], False

    return times, False


def sample_transfer_times(
    station: StationMeta,
    platform_from: str | None,
    platform_to: str | None,
    profile: TransferProfile,
    n: int,
    rng: random.Random,
    params: dict[str, Any] | None = None,
) -> list[float]:
    """Lognormal transfer time samples (§1.2)."""
    cfg = (params or load_params())["transfer"]
    both_known = bool(platform_from and platform_to)
    if both_known:
        a, b = str(platform_from), str(platform_to)
        p90 = station.transfer_p90_by_platform_pair.get(
            f"{a}|{b}",
            station.transfer_p90_by_platform_pair.get(f"{b}|{a}", station.transfer_p90_default_sec),
        )
        sigma = float(cfg["log_sigma_known"])
    else:
        p90 = station.transfer_p90_default_sec
        sigma = float(cfg["log_sigma_unknown"])

    mult = float(cfg["profile_multiplier"][profile])
    median_sec = max(30.0, (float(p90) * mult) / math.exp(1.2816 * sigma))
    mu = math.log(median_sec)
    return [rng.lognormvariate(mu, sigma) for _ in range(n)]
