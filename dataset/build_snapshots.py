"""Build snapshot ML table from feed_steps.jsonl + actuals.parquet (§2.4, §2.5)."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from fogmode.adapters.indian_rail import parse_indian_rail_step
from fogmode.features import FEATURES_V1, build_features
from fogmode.params import load_params
from fogmode.state import apply_observation, update_feed_health
from fogmode.types import FeedHealth, StopSchedule, TrainSchedule, TrainState

ROOT = Path(__file__).resolve().parents[1]


def build_schedules_from_actuals(actuals: pd.DataFrame) -> dict[str, TrainSchedule]:
    schedules: dict[str, TrainSchedule] = {}
    for tk, grp in actuals.groupby("train_key", sort=False):
        grp = grp.sort_values("stop_seq")
        stops = [
            StopSchedule(
                seq=int(r.stop_seq),
                station_id=str(r.station_id),
                stop_id=f"{r.station_id}_{r.platform}",
                platform=str(r.platform),
                arr_ts=int(r.sched_arr_ts),
                dep_ts=int(r.sched_dep_ts),
            )
            for r in grp.itertuples(index=False)
        ]
        schedules[str(tk)] = TrainSchedule(
            train_key=str(tk),
            service_date=str(grp["service_date"].iloc[0]),
            route_id="nr-ncr-ecr-fog-belt",
            headsign=str(grp["station_id"].iloc[-1]),
            stops=stops,
        )
    return schedules


def main() -> None:
    """Skeleton entrypoint: replays feed_steps.jsonl into snapshot training rows."""
    proc = ROOT / "data" / "processed"
    actuals_path = proc / "actuals.parquet"
    steps_path = proc / "feed_steps.jsonl"
    if not (actuals_path.exists() and steps_path.exists()):
        raise FileNotFoundError("Run scripts/build_indian_rail_dataset.py first.")

    params = load_params()
    actuals = pd.read_parquet(actuals_path)
    schedules = build_schedules_from_actuals(actuals)
    states: dict[str, TrainState] = {tk: TrainState(train_key=tk) for tk in schedules}
    health = FeedHealth(feed_id="indian-railways-ntes")

    # Quick smoke preview of first 10 steps (Phase 5 expands to full snapshot export + leakage checks)
    sample_rows = []
    with open(steps_path, "r", encoding="utf-8") as f:
        for i, line in enumerate(f):
            if i >= 10:
                break
            as_of_ts, fetch_ok, hdr_ts, obs_list = parse_indian_rail_step(json.loads(line))
            health = update_feed_health(health, as_of_ts, fetch_ok, hdr_ts, params)
            for obs in obs_list:
                if obs.train_key in states:
                    states[obs.train_key], _ = apply_observation(states[obs.train_key], obs, params)
                    sched = schedules[obs.train_key]
                    feats = build_features(
                        states[obs.train_key], sched, sched.stops[-1].seq, "ARR", as_of_ts, health.status
                    )
                    sample_rows.append({"train_key": obs.train_key, "as_of_ts": as_of_ts, **feats})

    print(f"Snapshot builder ready. Frozen FEATURES_V1={FEATURES_V1}. Sampled {len(sample_rows)} rows from first 10 steps.")


if __name__ == "__main__":
    main()
