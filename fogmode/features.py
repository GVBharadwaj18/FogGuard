"""Frozen FEATURES_V1 schema and feature builder (§2.4)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Literal

from fogmode.types import FeedStatus, TrainSchedule, TrainState

# Frozen feature order for the ML delay-residual quantile model (§2.4)
FEATURES_V1: tuple[str, ...] = (
    "delay_obs_sec",
    "has_target_pred",
    "run_remaining_sec",
    "stops_remaining",
    "obs_age_sec",
    "silence_ratio",
    "delay_trend_sec",
    "feed_ok",
    "target_is_dep",
    "hour_local",
    "is_weekend",
)

IST = timezone(timedelta(hours=5, minutes=30))


def compute_silence_ratio(state: TrainState, as_of_ts: int) -> float:
    if state.observed_ts <= 0:
        return 0.0
    obs_age = max(0, as_of_ts - state.observed_ts)
    return float(obs_age) / max(float(state.update_gap_ewma_sec), 60.0)


def build_features(
    state: TrainState,
    sched: TrainSchedule,
    target_seq: int,
    target_kind: Literal["ARR", "DEP"],
    as_of_ts: int,
    feed_status: FeedStatus,
    tz_offset_hours: float = 5.5,
) -> dict[str, float]:
    """Build the exact FEATURES_V1 dictionary for a train at target_seq."""
    target_stop = sched.stop_by_seq(target_seq)
    if target_stop is None:
        raise ValueError(f"Unknown target_seq={target_seq} for train_key={sched.train_key}")

    target_sched_ts = target_stop.dep_ts if target_kind == "DEP" else target_stop.arr_ts
    pred_map = state.pred_dep_delay if target_kind == "DEP" else state.pred_arr_delay

    has_target_pred = 1.0 if target_seq in pred_map else 0.0
    if target_seq in pred_map:
        delay_obs_sec = float(pred_map[target_seq])
    elif state.delay_sec is not None:
        delay_obs_sec = float(state.delay_sec)
    else:
        delay_obs_sec = 0.0

    ref_seq = state.ref_seq if state.ref_seq is not None else sched.stops[0].seq
    ref_stop = sched.stop_by_seq(ref_seq) or sched.stops[0]
    ref_sched_ts = ref_stop.arr_ts if ref_stop.arr_ts else ref_stop.dep_ts

    run_remaining_sec = max(0.0, float(target_sched_ts - ref_sched_ts))
    stops_remaining = max(0.0, float(target_seq - ref_seq))

    obs_age_sec = max(0.0, float(as_of_ts - state.observed_ts)) if state.observed_ts > 0 else 0.0
    silence_ratio = compute_silence_ratio(state, as_of_ts)
    if state.delay_sec is not None and state.prev_delay_sec is not None:
        delay_trend_sec = float(state.delay_sec - state.prev_delay_sec)
    else:
        delay_trend_sec = 0.0

    tz = timezone(timedelta(hours=tz_offset_hours))
    dt_local = datetime.fromtimestamp(target_sched_ts, tz=tz)

    return {
        "delay_obs_sec": delay_obs_sec,
        "has_target_pred": has_target_pred,
        "run_remaining_sec": run_remaining_sec,
        "stops_remaining": stops_remaining,
        "obs_age_sec": obs_age_sec,
        "silence_ratio": silence_ratio,
        "delay_trend_sec": delay_trend_sec,
        "feed_ok": 1.0 if feed_status == "OK" else 0.0,
        "target_is_dep": 1.0 if target_kind == "DEP" else 0.0,
        "hour_local": float(dt_local.hour),
        "is_weekend": 1.0 if dt_local.weekday() >= 5 else 0.0,
    }
