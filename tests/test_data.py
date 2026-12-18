"""Phase 2. Data checks from design.md §4: delay range, event-time order, every stop has a cell, no run in two splits.

Needs data/processed/ (built by pipeline/prepare.py); skipped when the data isn't on this machine.
"""
import json
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
STOPS = ROOT / "data" / "processed" / "stops.parquet"
if not STOPS.exists():
    pytest.skip("data/processed/stops.parquet not built (run pipeline/prepare.py)", allow_module_level=True)

P = json.loads((ROOT / "config" / "params.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def stops():
    return pd.read_parquet(STOPS)


def test_delay_range(stops):
    d = stops["delay"].dropna()
    assert d.between(P["clean"]["delay_min"], P["clean"]["delay_max"]).all()


def test_event_times_in_order(stops):
    v = stops[stops["delay"].notna()].sort_values(["run_id", "station_no"])
    back = v["event_ts"] < v.groupby("run_id")["event_ts"].shift(1)
    assert not back.any()


def test_every_window_stop_has_a_cell(stops):
    assert stops.loc[stops["in_window"], "cell_id"].notna().all()


def test_splits_by_date(stops):
    assert stops.groupby("run_id")["split"].nunique().max() == 1
    for name, (lo, hi) in P["split"].items():
        d = stops.loc[stops["split"] == name, "journey_date"]
        assert d.min() >= pd.Timestamp(lo) and d.max() <= pd.Timestamp(hi)


def test_one_row_per_run_stop(stops):
    assert not stops.duplicated(["run_id", "station_no"]).any()


def test_no_unconfirmed_last_stop_spike(stops):
    v = stops[stops["delay"].notna()].sort_values(["run_id", "station_no"])
    g = v.groupby("run_id")["delay"]
    spike = (v["delay"] - g.shift(1) > P["clean"]["last_stop_jump_max"]) & g.shift(-1).isna()
    assert not spike.any()
