"""Phase 2. Checks on data/processed/ from design.md §4 (skipped until prepare.py has run)."""
import json
import pathlib

import pandas as pd
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
P = ROOT / "data" / "processed"
if not (P / "stops.parquet").exists():
    pytest.skip("run pipeline/prepare.py first", allow_module_level=True)

PARAMS = json.loads((ROOT / "config" / "params.json").read_text())
S = pd.read_parquet(P / "stops.parquet")
V = S[S.delay.notna()]


def test_delay_range():
    c = PARAMS["clean"]
    assert V.delay.between(c["delay_min"], c["delay_max"]).all()


def test_event_times_increase_within_each_run():
    back = V.sort_values("station_no").groupby(["train_no", "journey_date"]).event_ts.apply(lambda e: (e.diff() < 0).sum())
    assert back.sum() == 0


def test_event_time_is_schedule_plus_delay():
    assert ((V.event_ts - V.sched_ts) == V.delay * 60).all()


def test_every_stop_has_a_cell_and_reported_stops_have_weather():
    assert S.cell_id.notna().all()
    assert V.vis_m.notna().all()


def test_split_follows_journey_date_and_no_run_in_two_splits():
    sp = PARAMS["split"]
    for name, (lo, hi) in sp.items():
        part = S[S.split == name].journey_date
        assert part.between(lo, hi).all(), name
    assert S.groupby(["train_no", "journey_date"]).split.nunique().max() == 1


def test_one_row_per_run_and_stop():
    assert not S.duplicated(["train_no", "journey_date", "station_no"]).any()


def test_recent_delay_only_uses_past_dates():
    # Recompute one (train, stop) series by hand: the mean over journey dates d-10 .. d-4.
    f = PARAMS["features"]
    key = V.groupby(["train_no", "station_no"]).size().idxmax()
    g = S[(S.train_no == key[0]) & (S.station_no == key[1])].set_index(pd.to_datetime(S.journey_date[
        (S.train_no == key[0]) & (S.station_no == key[1])]))
    for d, row in g.sample(20, random_state=0).iterrows():
        past = g.delay[(g.index >= d - pd.Timedelta(days=f["recent_from_days"])) &
                       (g.index <= d - pd.Timedelta(days=f["recent_to_days"]))].dropna()
        expected = past.mean() if len(past) >= 2 else float("nan")
        assert (pd.isna(expected) and pd.isna(row.recent_delay)) or abs(expected - row.recent_delay) < 1e-9


def test_weather_hours_complete_per_cell():
    wx = pd.read_parquet(P / "weather_hourly.parquet")
    n = wx.groupby("cell_id").hour_ts.agg(["count", "min", "max"])
    assert ((n["max"] - n["min"]) // 3600 + 1 == n["count"]).all()
    assert wx[["vis_m", "temp_c", "rh_pct", "wind_kmh", "precip_mm"]].notna().all().all()


def test_no_placeholder_zeros_left():
    # No exactly-0 delay may sit between a report >= 30 min late and a report >= 15 min late (design.md §4 step 5).
    c = PARAMS["clean"]
    v = V.sort_values(["train_no", "journey_date", "station_no"])
    run = v.train_no + v.journey_date
    nz = v.delay.where(v.delay != 0)
    before = nz.groupby(run).ffill().groupby(run).shift()
    after = nz.groupby(run).bfill().groupby(run).shift(-1)
    sandwiched = (v.delay == 0) & (before >= c["zero_before_min"]) & (after >= c["zero_after_min"])
    # only blocks made purely of zeros count, so compare against the nearest non-zero reports on both sides
    assert not sandwiched.any(), int(sandwiched.sum())


def test_every_window_station_has_reported_delays():
    # Fix E4: renamed stations (old codes in the delay file) must not end up empty.
    reported = V.groupby("station_code").size()
    assert set(S.station_code) == set(reported.index), set(S.station_code) - set(reported.index)


def test_no_unconfirmed_last_stop_spike():
    # Fix E11: the last reported delay is never more than last_spike_min above the previous report.
    v = V.sort_values(["train_no", "journey_date", "station_no"])
    g = v.groupby(["train_no", "journey_date"])
    last = g.tail(1)
    prev = g.delay.shift().loc[last.index]
    assert not ((last.delay - prev) > PARAMS["clean"]["last_spike_min"]).any()


def test_visibility_capped():
    # Fix W6: visibility is capped, so the forecast model's 24,140 m ceiling never reaches the model.
    assert V.vis_m.max() <= PARAMS["weather"]["vis_cap_m"]
