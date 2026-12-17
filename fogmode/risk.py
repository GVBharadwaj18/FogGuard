"""Monte Carlo connection-risk assessment and Plan B selection (§1.1, §1.5, §2.7)."""

from __future__ import annotations

import hashlib
import random
from statistics import median
from typing import Any

from fogmode.distributions import baseline_quantiles, sample_stop_times, sample_transfer_times
from fogmode.features import build_features
from fogmode.model import DelayQuantileModel
from fogmode.params import load_params
from fogmode.types import (
    FeedStatus,
    Journey,
    PMissSource,
    PlanBCandidate,
    RiskAssessment,
    StationMeta,
    TrainSchedule,
    TrainState,
)


def _seeded_rng(journey_id: str, train_key: str) -> random.Random:
    digest = hashlib.sha256(f"{journey_id}|{train_key}".encode("utf-8")).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


def _predict_stop_quantiles(
    state: TrainState,
    sched: TrainSchedule,
    target_seq: int,
    target_kind: str,
    as_of_ts: int,
    feed_status: FeedStatus,
    model: DelayQuantileModel | None,
    params: dict[str, Any],
) -> tuple[list[float], PMissSource]:
    has_obs = state.observed_ts > 0 and state.delay_sec is not None
    feats = build_features(state, sched, target_seq, target_kind, as_of_ts, feed_status)  # type: ignore[arg-type]

    if not has_obs:
        qs = baseline_quantiles(0.0, feats["run_remaining_sec"], 0.0, has_obs=False, params=params)
        return qs, "BASELINE"

    if model is not None:
        m_qs = model.predict_quantiles(feats)
        if m_qs is not None:
            return m_qs, "MODEL"

    qs = baseline_quantiles(
        feats["delay_obs_sec"],
        feats["run_remaining_sec"],
        feats["obs_age_sec"],
        has_obs=True,
        params=params,
    )
    return qs, "BASELINE"


def _resolve_platform(state: TrainState, sched: TrainSchedule, seq: int) -> str | None:
    if seq in state.platform_by_seq:
        return state.platform_by_seq[seq]
    stop = sched.stop_by_seq(seq)
    return stop.platform if stop else None


def select_backup(
    journey: Journey,
    leg1_arr_samples: list[float],
    leg1_platform: str | None,
    station: StationMeta,
    candidates: list[tuple[TrainSchedule, TrainState, int, int]],
    as_of_ts: int,
    feed_status: FeedStatus,
    model: DelayQuantileModel | None,
    params: dict[str, Any],
) -> tuple[PlanBCandidate | None, int | None]:
    """Evaluate Plan B candidates (§1.5). Each candidate tuple is (sched, state, board_seq, alight_seq)."""
    p_cfg = params["policy"]
    r_cfg = params["risk"]
    n = int(r_cfg["mc_samples"])
    door_c = float(r_cfg["door_close_margin_sec"])
    min_make = float(p_cfg["backup_min_p_make"])
    risky_min = float(p_cfg["backup_risky_min_p_make"])

    passing: list[PlanBCandidate] = []
    risky_pool: list[PlanBCandidate] = []
    max_dep_ts: int | None = None

    for cand_sched, cand_state, b_seq, a_seq in candidates:
        if cand_sched.train_key == journey.leg2_train_key:
            continue
        if cand_state.cancelled or b_seq in cand_state.skipped_seqs or a_seq in cand_state.skipped_seqs:
            continue
        b_stop = cand_sched.stop_by_seq(b_seq)
        a_stop = cand_sched.stop_by_seq(a_seq)
        if b_stop is None or a_stop is None or b_seq >= a_seq:
            continue
        if b_seq in cand_state.actual_dep_ts:
            continue  # already departed

        rng_c = _seeded_rng(journey.journey_id, cand_sched.train_key)
        dep_qs, _ = _predict_stop_quantiles(cand_state, cand_sched, b_seq, "DEP", as_of_ts, feed_status, model, params)
        dep_samples, _ = sample_stop_times(cand_state, cand_sched, b_seq, "DEP", as_of_ts, feed_status, dep_qs, n, rng_c, params)
        est_dep_p50 = int(round(median(dep_samples)))
        if as_of_ts > est_dep_p50 + int(r_cfg["end_grace_sec"]):
            continue

        arr_qs, _ = _predict_stop_quantiles(cand_state, cand_sched, a_seq, "ARR", as_of_ts, feed_status, model, params)
        arr_samples, _ = sample_stop_times(cand_state, cand_sched, a_seq, "ARR", as_of_ts, feed_status, arr_qs, n, rng_c, params)
        est_arr_p50 = int(round(median(arr_samples)))

        cand_plat = _resolve_platform(cand_state, cand_sched, b_seq)
        t_samples = sample_transfer_times(
            station, leg1_platform, cand_plat, journey.transfer_profile, n, rng_c, params
        )
        made_cnt = sum(1 for a, t, d in zip(leg1_arr_samples, t_samples, dep_samples) if a + t + door_c <= d)
        p_make = made_cnt / float(n)
        max_dep_ts = est_dep_p50 if max_dep_ts is None else max(max_dep_ts, est_dep_p50)

        item = PlanBCandidate(
            train_key=cand_sched.train_key,
            board_seq=b_seq,
            alight_seq=a_seq,
            sched_dep_ts=b_stop.dep_ts,
            sched_arr_ts=a_stop.arr_ts,
            est_dep_p50_ts=est_dep_p50,
            est_arr_p50_ts=est_arr_p50,
            p_make=round(p_make, 4),
            risky=p_make < min_make,
            platform=cand_plat,
        )
        if p_make >= min_make:
            passing.append(item)
        elif p_make >= risky_min:
            risky_pool.append(item)

    if passing:
        # 1. Keep last notified Plan B if it still passes
        if journey.last_notified_backup_train_key:
            for c in passing:
                if c.train_key == journey.last_notified_backup_train_key:
                    return c, max_dep_ts
        # 2. Earliest estimated arrival at destination
        passing.sort(key=lambda c: (c.est_arr_p50_ts, -c.p_make))
        return passing[0], max_dep_ts

    if risky_pool:
        risky_pool.sort(key=lambda c: (-c.p_make, c.est_arr_p50_ts))
        return risky_pool[0], max_dep_ts

    return None, max_dep_ts


def assess_risk(
    journey: Journey,
    leg1_sched: TrainSchedule,
    leg1_state: TrainState,
    leg2_sched: TrainSchedule,
    leg2_state: TrainState,
    station: StationMeta,
    backup_candidates: list[tuple[TrainSchedule, TrainState, int, int]],
    as_of_ts: int,
    feed_status: FeedStatus,
    model: DelayQuantileModel | None = None,
    params: dict[str, Any] | None = None,
) -> RiskAssessment:
    """Estimate connection miss probability p_miss and best Plan B at decision time as_of_ts."""
    p = params or load_params()
    r_cfg = p["risk"]
    n = int(r_cfg["mc_samples"])
    door_c = float(r_cfg["door_close_margin_sec"])

    leg1_cancelled = (
        leg1_state.cancelled or journey.leg1_alight_seq in leg1_state.skipped_seqs
    )
    leg2_cancelled = (
        leg2_state.cancelled
        or journey.leg2_board_seq in leg2_state.skipped_seqs
        or journey.leg2_alight_seq in leg2_state.skipped_seqs
    )

    rng1 = _seeded_rng(journey.journey_id, leg1_sched.train_key)
    q1, src1 = _predict_stop_quantiles(
        leg1_state, leg1_sched, journey.leg1_alight_seq, "ARR", as_of_ts, feed_status, model, p
    )
    a_samples, a_rule = sample_stop_times(
        leg1_state, leg1_sched, journey.leg1_alight_seq, "ARR", as_of_ts, feed_status, q1, n, rng1, p
    )

    rng2 = _seeded_rng(journey.journey_id, leg2_sched.train_key)
    q2, _ = _predict_stop_quantiles(
        leg2_state, leg2_sched, journey.leg2_board_seq, "DEP", as_of_ts, feed_status, model, p
    )
    d_samples, d_rule = sample_stop_times(
        leg2_state, leg2_sched, journey.leg2_board_seq, "DEP", as_of_ts, feed_status, q2, n, rng2, p
    )

    p1 = _resolve_platform(leg1_state, leg1_sched, journey.leg1_alight_seq)
    p2 = _resolve_platform(leg2_state, leg2_sched, journey.leg2_board_seq)
    t_samples = sample_transfer_times(station, p1, p2, journey.transfer_profile, n, rng1, p)

    a_med = median(a_samples)
    d_med = median(d_samples)
    t_med = median(t_samples)
    tau_sec = a_med - as_of_ts
    slack_p50_sec = (d_med - a_med) - (t_med + door_c)
    leg1_delay_p50_sec = a_med - journey.leg1_sched_arr_ts
    leg1_obs_age_sec = (as_of_ts - leg1_state.observed_ts) if leg1_state.observed_ts > 0 else 0

    # Use the predicted (uncut) median: the "no earlier than now" cutoff keeps d_med >= as_of - 60,
    # so testing against d_med would never treat a silent leg 2 as departed.
    leg2_departed = (
        journey.leg2_board_seq in leg2_state.actual_dep_ts
        or as_of_ts > journey.leg2_sched_dep_ts + max(0.0, q2[2]) + int(r_cfg["end_grace_sec"])
    )

    if leg1_cancelled:
        p_miss = 1.0
        p_miss_source: PMissSource = "RULE"
    elif leg2_cancelled:
        p_miss = 1.0
        p_miss_source = "RULE"
    else:
        miss_cnt = sum(1 for a, t, d in zip(a_samples, t_samples, d_samples) if (a + t + door_c) > d)
        p_miss = miss_cnt / float(n)
        p_miss_source = "RULE" if (a_rule and d_rule) else src1

    leg2_certain_missed = leg2_cancelled or (leg2_departed and p_miss >= 0.5)

    backup, max_dep_ts = select_backup(
        journey, a_samples, p1, station, backup_candidates, as_of_ts, feed_status, model, p
    )
    wait_sec = (backup.est_dep_p50_ts - d_med) if backup is not None else None

    return RiskAssessment(
        as_of_ts=as_of_ts,
        p_miss=round(p_miss, 4),
        p_miss_source=p_miss_source,
        tau_sec=round(tau_sec, 1),
        slack_p50_sec=round(slack_p50_sec, 1),
        leg1_delay_p50_sec=round(leg1_delay_p50_sec, 1),
        leg1_obs_age_sec=leg1_obs_age_sec,
        leg1_certain_cancelled=leg1_cancelled,
        leg2_certain_missed=leg2_certain_missed,
        leg2_departed=leg2_departed,
        backup=backup,
        wait_sec=round(wait_sec, 1) if wait_sec is not None else None,
        all_candidates_max_dep_ts=max_dep_ts,
    )
