"""Phase 4. Leakage checks from design.md §5.2: every input is known at as_of.

Needs data/processed/rows_*.parquet (pipeline/build_rows.py); skipped when the data isn't on this machine.
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
PROC = ROOT / "data" / "processed"
if not (PROC / "rows_train.parquet").exists():
    pytest.skip("rows not built (run pipeline/build_rows.py)", allow_module_level=True)
sys.path.insert(0, str(ROOT))
from pipeline.build_rows import build, seed_for  # noqa: E402

P = json.loads((ROOT / "config" / "params.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def rows():
    return pd.concat([pd.read_parquet(PROC / f"rows_{s}.parquet") for s in ("train", "val", "test")],
                     ignore_index=True)


@pytest.fixture(scope="module")
def stops():
    return pd.read_parquet(PROC / "stops.parquet")


def test_label_after_as_of(rows):
    assert (rows["target_ts"] > rows["as_of_ts"]).all()


def test_inputs_not_after_as_of(rows):
    prev = rows["prev_event_ts"].dropna()
    assert (prev <= rows.loc[prev.index, "as_of_ts"]).all()
    if "weather_hour_ts" in rows:
        assert (rows["weather_hour_ts"] <= rows["as_of_ts"]).all()
        assert (rows["as_of_ts"] - rows["weather_hour_ts"] < 3600).all()
        assert rows["temp_i"].notna().all() and rows["fog_j_now"].notna().all()  # weather covers every as_of


def test_recent_delay_uses_only_old_dates(rows, stops):
    lo, hi = P["features"]["recent_from_days"], P["features"]["recent_to_days"]
    sample = rows.dropna(subset=["recent_delay_j"]).sample(300, random_state=0)
    s = stops.set_index(["train_no", "station_no"]).sort_index()
    for _, r in sample.iterrows():
        g = s.loc[(r["train_no"], r["j_station_no"])]
        d = r["journey_date"]
        win = g[(g["journey_date"] >= d - pd.Timedelta(days=lo)) & (g["journey_date"] <= d - pd.Timedelta(days=hi))]
        assert np.isclose(win["delay"].mean(), r["recent_delay_j"]), (r["run_id"], r["j_station_no"])


def test_no_date_in_two_splits(rows):
    assert rows.groupby("journey_date")["split"].nunique().max() == 1


def test_deterministic(stops):
    runs = sorted(stops["run_id"].unique())[:200]
    sub = stops[stops["run_id"].isin(runs)]
    a, _ = build(sub, None, P)
    b, _ = build(sub.sample(frac=1, random_state=1), None, P)  # input order must not matter
    pd.testing.assert_frame_equal(a, b)
    assert seed_for("12301", "2025-03-01", 4) == seed_for("12301", "2025-03-01", 4)


def test_network_features_use_only_earlier_reports(rows):
    """Recompute j_others_* and path_others_* by brute force on a sample: reports in [as_of - 2 h, as_of)."""
    net = pd.read_parquet(PROC / "reports.parquet")
    routes = pd.read_parquet(PROC / "routes.parquet").set_index(["train_no", "station_no"])["station_code"]
    look = P["features"]["network_lookback_min"] * 60
    by_station = {k: g for k, g in net.groupby("station_code")}
    empty = net.iloc[:0]
    for _, r in rows.sample(200, random_state=2).iterrows():
        t0, t1 = r["as_of_ts"] - look, r["as_of_ts"]
        g = by_station.get(r["j_code"], empty)
        w = g[(g["event_ts"] >= t0) & (g["event_ts"] < t1)]
        assert r["j_others_n_2h"] == len(w)
        if len(w):
            assert np.isclose(r["j_others_delay_2h"], w["delay"].clip(-120, 600).mean())
        path = [routes[(r["train_no"], k)] for k in range(r["i_station_no"] + 1, r["j_station_no"] + 1)]
        n = sum(int(((x := by_station.get(c, empty))["event_ts"] >= t0).mul(x["event_ts"] < t1).sum()) for c in path)
        assert r["path_others_n_2h"] == n


def test_recent_delta_uses_only_old_dates(rows, stops):
    lo, hi = P["features"]["recent_from_days"], P["features"]["recent_to_days"]
    s = stops[stops["delay"].notna()].set_index(["train_no", "journey_date", "station_no"])["delay"]
    for _, r in rows.dropna(subset=["recent_delta_ij"]).sample(200, random_state=3).iterrows():
        diffs = []
        for k in range(hi, lo + 1):
            d = r["journey_date"] - pd.Timedelta(days=k)
            a, b = (r["train_no"], d, r["i_station_no"]), (r["train_no"], d, r["j_station_no"])
            if a in s.index and b in s.index:
                diffs.append(s[b] - s[a])
        assert len(diffs) >= 2 and np.isclose(np.mean(diffs), r["recent_delta_ij"])


def test_last3_uses_only_runs_that_passed_j_before_as_of(rows, stops):
    """Brute force: the train's last 3 earlier runs (up to 10 days back) whose event at j is before as_of."""
    v = stops[stops["delay"].notna()].set_index(["train_no", "journey_date", "station_no"])[["delay", "event_ts"]]
    for _, r in rows.dropna(subset=["last3_delta_ij"]).sample(200, random_state=4).iterrows():
        got = []
        for k in range(1, 11):
            d = r["journey_date"] - pd.Timedelta(days=k)
            a, b = (r["train_no"], d, r["i_station_no"]), (r["train_no"], d, r["j_station_no"])
            if a in v.index and b in v.index and v.loc[b, "event_ts"] < r["as_of_ts"]:
                got.append(v.loc[b, "delay"] - v.loc[a, "delay"])
            if len(got) == 3:
                break
        assert len(got) >= 2 and np.isclose(np.mean(got), r["last3_delta_ij"])
