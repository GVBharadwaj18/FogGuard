"""Pure state transition helpers for train telemetry and feed health (§1.3)."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from fogmode.params import load_params
from fogmode.types import FeedHealth, TrainObservation, TrainState


def _merge_actuals(state: TrainState, obs: TrainObservation) -> None:
    """Merge factual timestamps/skips/cancellations even from late-arriving older reports."""
    if obs.cancelled:
        state.cancelled = True
    for s in obs.stops:
        if s.skipped:
            state.skipped_seqs.add(s.seq)
        if s.arr_actual_ts is not None:
            state.actual_arr_ts[s.seq] = s.arr_actual_ts
        if s.dep_actual_ts is not None:
            state.actual_dep_ts[s.seq] = s.dep_actual_ts
        if s.arr_actual_ts is not None or s.dep_actual_ts is not None:
            state.last_passed_seq = max(state.last_passed_seq, s.seq)  # late backlog facts count too
        if s.platform is not None and obs.observed_ts >= state.observed_ts:
            state.platform_by_seq[s.seq] = s.platform


def apply_observation(
    state: TrainState,
    obs: TrainObservation,
    params: dict[str, Any] | None = None,
) -> tuple[TrainState, bool]:
    """Apply one TrainObservation to TrainState.

    Returns (new_state, accepted_as_newer).
    - Caps observed_ts at received_ts (clock skew guard).
    - Rejects duplicate or older observed_ts for state progression, while still merging actuals.
    """
    cfg = (params or load_params())["ingest"]
    new_state = deepcopy(state)
    capped_obs_ts = min(obs.observed_ts, obs.received_ts)

    if capped_obs_ts <= new_state.observed_ts:
        _merge_actuals(new_state, obs)
        return new_state, False

    if new_state.observed_ts > 0:
        gap = max(1.0, float(capped_obs_ts - new_state.observed_ts))
        alpha = float(cfg["gap_ewma_alpha"])
        new_state.update_gap_ewma_sec = alpha * gap + (1.0 - alpha) * new_state.update_gap_ewma_sec
    else:
        new_state.update_gap_ewma_sec = float(cfg["gap_ewma_init_sec"])

    new_state.prev_delay_sec = new_state.delay_sec
    new_state.observed_ts = capped_obs_ts
    new_state.received_ts = obs.received_ts
    new_state.obs_count += 1
    _merge_actuals(new_state, obs)

    # Refresh predicted delay maps and choose ref_seq / delay_sec
    ref_seq: int | None = None
    ref_delay: int | None = None
    for s in sorted(obs.stops, key=lambda x: x.seq):
        if s.arr_delay_sec is not None:
            new_state.pred_arr_delay[s.seq] = s.arr_delay_sec
        if s.dep_delay_sec is not None:
            new_state.pred_dep_delay[s.seq] = s.dep_delay_sec

        has_actual = s.arr_actual_ts is not None or s.dep_actual_ts is not None
        cand_delay = s.arr_delay_sec if s.arr_delay_sec is not None else s.dep_delay_sec
        if has_actual and cand_delay is not None:
            ref_seq, ref_delay = s.seq, cand_delay
        elif ref_seq is None and cand_delay is not None:
            ref_seq, ref_delay = s.seq, cand_delay

    if ref_seq is not None:
        new_state.ref_seq = ref_seq
        new_state.delay_sec = ref_delay

    return new_state, True


def update_feed_health(
    health: FeedHealth,
    as_of_ts: int,
    fetch_ok: bool,
    feed_header_ts: int | None,
    params: dict[str, Any] | None = None,
) -> FeedHealth:
    """Update FeedHealth according to §1.3 / §3.7 staleness and outage thresholds."""
    cfg = (params or load_params())["ingest"]
    stale_after = int(cfg["feed_stale_after_sec"])
    down_after = int(cfg["feed_down_after_failures"])

    nxt = deepcopy(health)
    if not fetch_ok:
        nxt.consecutive_failures += 1
        if nxt.consecutive_failures >= down_after:
            nxt.status = "DOWN"
        elif nxt.status == "OK":
            nxt.status = "DEGRADED"
        return nxt

    nxt.consecutive_failures = 0
    nxt.last_success_ts = as_of_ts
    hdr = feed_header_ts if feed_header_ts is not None else as_of_ts
    if hdr > nxt.last_header_ts:
        nxt.last_header_ts = hdr
        nxt.last_header_change_ts = as_of_ts
    elif nxt.last_header_change_ts == 0:
        nxt.last_header_change_ts = as_of_ts

    if (as_of_ts - nxt.last_header_change_ts) >= stale_after:
        nxt.status = "DEGRADED"
    else:
        nxt.status = "OK"
    return nxt
