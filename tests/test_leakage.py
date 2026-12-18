"""Phase 4. Leakage checks on the training rows (design.md §5.2). Skipped until pipeline/build_rows.py has run.

Each input is either checked against its time rule or recomputed by brute force from stops.parquet on a sample.
"""
import json
import pathlib
import sys

import numpy as np
import pandas as pd
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
P = ROOT / "data" / "processed"
if not (P / "rows_val.parquet").exists():
    pytest.skip("run pipeline/build_rows.py first", allow_module_level=True)
sys.path.insert(0, str(ROOT))
from fogmode.features import FEATURES_V2  # noqa: E402

PARAMS = json.loads((ROOT / "config" / "params.json").read_text())
R = pd.concat([pd.read_parquet(P / f"rows_{n}.parquet") for n in ["val", "test"]], ignore_index=True)
S = pd.read_parquet(P / "stops.parquet")
V = S[S.delay.notna()]
SAMPLE = R.sample(200, random_state=1)


def test_label_after_as_of():
    assert (R.target_ts > R.as_of).all()
    assert R.label_delta.notna().all()


def test_inputs_not_after_as_of():
    assert (R.i_event_ts <= R.as_of).all()
    assert ((R.wx_hour <= R.as_of) & (R.as_of - R.wx_hour < 3600)).all()
    assert R[["vis_i", "min_vis_ahead", "temp_i", "rh_i", "wind_i", "precip_3h_i", "fog_hours_12h_i"]].notna().all().all()


def test_no_newer_report_of_the_same_run_before_as_of():
    # as_of stays before the run's next report, so stop i really is the latest report (mins_since_report is honest)
    for row in SAMPLE.itertuples():
        own = V[(V.train_no == row.train_no) & (V.journey_date == row.journey_date)]
        assert not ((own.event_ts > row.i_event_ts) & (own.event_ts <= row.as_of)).any()


def test_recent_delay_j_is_the_past_only_value_from_stops():
    key = ["train_no", "journey_date", "station_no"]
    m = SAMPLE.merge(S[key + ["recent_delay"]], left_on=["train_no", "journey_date", "j_station_no"], right_on=key)
    assert len(m) == len(SAMPLE)
    assert np.allclose(m.recent_delay_j, m.recent_delay, equal_nan=True)


def test_network_delay_uses_only_other_runs_earlier_reports():
    w = PARAMS["features"]["network_window_min"] * 60
    for row in SAMPLE.itertuples():
        other = V[~((V.train_no == row.train_no) & (V.journey_date == row.journey_date))]
        win = other[(other.event_ts > row.as_of - w) & (other.event_ts <= row.as_of)]
        expected = win.delay.mean() if len(win) else np.nan
        assert np.isclose(row.network_delay_60m, expected, equal_nan=True), (row.Index, row.network_delay_60m, expected)


def test_min_vis_ahead_by_brute_force():
    wx = pd.read_parquet(P / "weather_hourly.parquet").set_index(["cell_id", "hour_ts"]).vis_m
    route = S.drop_duplicates(["train_no", "station_no"])
    for row in SAMPLE.head(100).itertuples():
        r = route[(route.train_no == row.train_no) & (route.station_no > row.i_station_no) & (route.station_no <= row.j_station_no)]
        assert np.isclose(row.min_vis_ahead, min(wx[(c, row.wx_hour)] for c in r.cell_id))


def test_no_date_in_two_splits():
    tr = pd.read_parquet(P / "rows_train.parquet", columns=["journey_date"]).journey_date.unique()
    sets = [set(tr), set(R[R.split == "val"].journey_date), set(R[R.split == "test"].journey_date)]
    assert not (sets[0] & sets[1] or sets[0] & sets[2] or sets[1] & sets[2])


def test_features_are_not_labels():
    assert not {"label_delta", "delay_j", "target_ts"} & set(FEATURES_V2)


def test_deterministic_on_shuffled_input():
    from pipeline.build_rows import build, load_inputs
    s, last_stop, wx, params = load_inputs()
    runs = s[["train_no", "journey_date"]].drop_duplicates().sample(40, random_state=0)
    sub = s.merge(runs)
    a = build(sub, last_stop, wx, params)
    b = build(sub.sample(frac=1, random_state=7), last_stop, wx, params)
    pd.testing.assert_frame_equal(a, b)
