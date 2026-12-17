"""Fit the statistical delay baseline (plan §1.2, Phase 5) on the TRAIN split and write it to model/params.json.

Learns, from real corridor actuals, how a train's delay changes between the last stop it passed and a
later stop, as quantiles per remaining scheduled run time. Also refits the prior for trains with no
reports yet and the "how early can a train arrive" floor. Validation/test days are never read.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DATA_PATH = ROOT / "data" / "processed" / "train_delay_weather_16stations.parquet"
PARAMS_PATH = ROOT / "model" / "params.json"
LEVELS = [0.05, 0.25, 0.5, 0.75, 0.95]
RUN_BUCKETS_MIN = [(0, 30), (30, 60), (60, 120), (120, 240), (240, 600)]
MIN_ROWS = 200


def fit(df: pd.DataFrame) -> dict:
    t = df[df["split"] == "train"].sort_values(["train_key", "seq"])
    prev = t.groupby("train_key")["arrival_delay_min"].shift(1)
    run_min = t["sched_run_from_prev_corridor_min"]
    ok = prev.notna() & (run_min > 0)
    change_sec = ((t["arrival_delay_min"] - prev) * 60.0)[ok]
    run_min = run_min[ok]

    anchors: list[list] = [[0.0, [0, 0, 0, 0, 0]]]  # no running left -> no change beyond report noise
    for lo, hi in RUN_BUCKETS_MIN:
        m = (run_min > lo) & (run_min <= hi)
        if int(m.sum()) < MIN_ROWS:
            continue
        qs = change_sec[m].quantile(LEVELS).round().astype(int).tolist()
        anchors.append([round(float(run_min[m].median()) * 60.0), qs])

    delay_sec = t["arrival_delay_min"] * 60.0
    return {
        "change_quantiles_by_run_sec": anchors,
        "prior_quantiles_sec": delay_sec.quantile(LEVELS).round().astype(int).tolist(),
        "min_delay_sec": int(delay_sec.quantile(0.001)),
    }


def main() -> None:
    fitted = fit(pd.read_parquet(DATA_PATH))
    for (r0, q0), (r1, q1) in zip(fitted["change_quantiles_by_run_sec"], fitted["change_quantiles_by_run_sec"][1:]):
        assert r1 > r0 and q1 == sorted(q1), "anchors must be increasing in run time with sorted quantiles"
    params = json.loads(PARAMS_PATH.read_text(encoding="utf-8"))
    params["delay_baseline"].update(fitted)
    PARAMS_PATH.write_text(json.dumps(params, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(fitted, indent=2))


if __name__ == "__main__":
    main()
