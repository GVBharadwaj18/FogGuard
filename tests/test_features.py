"""Phase 6. Serving features (fogmode.features.build_features) equal the training rows (pipeline/build_rows.py)."""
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
from fogmode.features import FEATURES_V2, build_features  # noqa: E402

IST_S = 19800


def test_serving_features_match_training_rows():
    rows = pd.read_parquet(P / "rows_val.parquet").sample(300, random_state=3)
    s = pd.read_parquet(P / "stops.parquet")
    wx = pd.read_parquet(P / "weather_hourly.parquet").set_index(["cell_id", "hour_ts"])
    last = pd.read_csv(ROOT / "data" / "raw" / "combined_schedule.csv", dtype={"train_no": str},
                       usecols=["train_no", "station_no"]).groupby("train_no").station_no.max()
    # sched_load: other scope runs scheduled at the same station within +-60 min (same rule as build_rows)
    load = {}
    for code, g in s.groupby("station_code"):
        t = np.sort(g.sched_ts.to_numpy())
        n = np.searchsorted(t, g.sched_ts + 3600, "right") - np.searchsorted(t, g.sched_ts - 3600, "left") - 1
        load.update(zip(zip(g.train_no, g.journey_date, g.station_no), n))
    v = s[s.delay.notna()]
    weather = lambda cell, hour: wx.loc[(cell, hour)].to_dict()

    for r in rows.itertuples():
        st = s[(s.train_no == r.train_no) & (s.journey_date == r.journey_date)]
        train = {"type_code": st.type_code.iloc[0], "last_station_no": int(last[r.train_no]),
                 "stops": {int(x.station_no): {"dist_km": x.dist_km, "sched_min": x.sched_min, "cell_id": x.cell_id}
                           for x in st.itertuples()}}
        reps = st[st.delay.notna() & (st.event_ts <= r.as_of)]
        midnight = int((pd.Timestamp(r.journey_date) - pd.Timedelta(seconds=IST_S)).timestamp())
        run = {"midnight_ts": midnight, "holiday_window": int(st.holiday_window.iloc[0]),
               "reports": {int(x.station_no): (x.delay, int(x.event_ts)) for x in reps.itertuples()},
               "recent_delay": {int(x.station_no): (None if pd.isna(x.recent_delay) else x.recent_delay) for x in st.itertuples()},
               "sched_load": {int(x.station_no): int(load[(r.train_no, r.journey_date, x.station_no)]) for x in st.itertuples()}}
        other = v[~((v.train_no == r.train_no) & (v.journey_date == r.journey_date))
                  & (v.event_ts > r.as_of - 3600) & (v.event_ts <= r.as_of)]
        net = other.delay.mean() if len(other) else None
        assert max(run["reports"]) == r.i_station_no  # stop i is the latest report at as_of
        f = build_features(train, run, r.i_station_no, r.j_station_no, int(r.as_of), net, weather)
        for name in FEATURES_V2:
            got, want = f[name], getattr(r, name)
            if name == "type_code":
                assert str(got) == str(want)
            elif want is None or pd.isna(want):
                assert got is None or pd.isna(got), name
            else:
                assert np.isclose(got, want), (name, got, want)
