"""Phase 4. Build the model training table (design.md §5).

One row = (run, last reported stop i, target stop j, prediction time as_of). Label = delay at j - delay at i.
Inputs: data/processed/stops.parquet, weather_hourly.parquet, data/raw/combined_schedule.csv (last stop per train).
Outputs: data/processed/rows_{train,val,test}.parquet and a "Phase 4" section in reports/data_card.md.
Run: python pipeline/build_rows.py
"""
import hashlib
import json
import pathlib
import sys

import numpy as np
import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from fogmode.features import FEATURES_V1, FEATURES_V2  # noqa: E402

P = ROOT / "data" / "processed"
IST_S = 19800  # IST = UTC + 5:30
META = ["train_no", "journey_date", "split", "i_station_no", "j_station_no", "i_code", "j_code", "j_is_hub",
        "i_event_ts", "as_of", "wx_hour", "target_ts", "delay_j", "label_delta"]


def seed_of(train_no, journey_date, station_no):
    """Stable seed (design.md §5.1): never Python's hash(), which changes every run."""
    return int.from_bytes(hashlib.sha256(f"{train_no}|{journey_date}|{station_no}".encode()).digest()[:8], "big")


def pairs_and_times(v, hub, f):
    """For each run: every reported stop i, its targets j (hub + 2 seeded extras) and its as_of times."""
    step, max_s = f["asof_step_min"] * 60, f["asof_max_h"] * 3600
    out_i, out_j, out_t = [], [], []
    for (train, date), g in v.groupby(["train_no", "journey_date"], sort=False):
        idx, sn, ev, code = g.index.to_numpy(), g.station_no.to_numpy(), g.event_ts.to_numpy(), g.station_code.to_numpy()
        for p in range(len(g) - 1):
            later = np.arange(p + 1, len(g))
            later = later[ev[later] > ev[p]]  # every label strictly after as_of (same-minute targets dropped)
            if not len(later):
                continue
            hubs = later[code[later] == hub]
            rest = later[code[later] != hub]
            k = min(f["extra_targets_per_obs"], len(rest))
            extra = np.random.default_rng(seed_of(train, date, sn[p])).choice(rest, k, replace=False) if k else rest[:0]
            targets = np.concatenate([hubs, np.sort(extra)])
            # as_of every 15 min after the report at i, while no newer report exists and within 3 h
            nxt = ev[p + 1]
            times = ev[p] + step * np.arange(max_s // step)
            times = times[times < nxt]  # targets are at or after the next report, so labels stay after as_of
            if not len(times):
                continue
            out_i.append(np.repeat(idx[p], len(targets) * len(times)))
            out_j.append(np.tile(idx[targets], len(times)))
            out_t.append(np.repeat(times, len(targets)))
    return np.concatenate(out_i), np.concatenate(out_j), np.concatenate(out_t)


def window_mean_excluding_own(ev, val, run, q_run, q_t, width):
    """Mean of `val` over reports with ev in (t - width, t], excluding the querying run's own reports. float64 sums."""
    o = np.argsort(ev, kind="stable")
    E, C = ev[o], np.concatenate([[0.0], np.cumsum(val[o], dtype=np.float64)])
    hi, lo = np.searchsorted(E, q_t, "right"), np.searchsorted(E, q_t - width, "right")
    tot, cnt = C[hi] - C[lo], hi - lo
    big = 10**10  # run * big + time keeps each run's reports contiguous and time-ordered
    key = run.astype(np.int64) * big + ev.astype(np.int64)
    o2 = np.argsort(key, kind="stable")
    K, C2 = key[o2], np.concatenate([[0.0], np.cumsum(val[o2], dtype=np.float64)])
    qk = q_run.astype(np.int64) * big
    h2 = np.searchsorted(K, qk + q_t.astype(np.int64), "right")
    l2 = np.searchsorted(K, qk + (q_t - width).astype(np.int64), "right")
    n = cnt - (h2 - l2)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(n > 0, (tot - (C2[h2] - C2[l2])) / n, np.nan)


def build(s, last_stop, wx, params):
    f, hub = params["features"], params["scope"]["hub"]
    s = s.sort_values(["train_no", "journey_date", "station_no"]).reset_index(drop=True)
    s["run"] = s.groupby(["train_no", "journey_date"], sort=False).ngroup()
    s["next_sched_ts"] = s.groupby("run").sched_ts.shift(-1)  # next window stop, reported or not
    # station load: other scope runs scheduled at the same station within +-60 min (timetable, known in advance)
    w = f["load_window_min"] * 60
    load = np.zeros(len(s))
    for _, g in s.groupby("station_code"):
        t = np.sort(g.sched_ts.to_numpy())
        load[g.index] = np.searchsorted(t, g.sched_ts + w, "right") - np.searchsorted(t, g.sched_ts - w, "left") - 1
    s["sched_load"] = load

    v = s[s.delay.notna()].copy()
    v["prev_delay"] = v.groupby("run").delay.shift()
    i, j, t = pairs_and_times(v, hub, f)
    I, J = v.loc[i], v.loc[j]
    a = lambda col, frame: frame[col].to_numpy()

    r = pd.DataFrame({
        "train_no": a("train_no", I), "journey_date": a("journey_date", I), "split": a("split", I),
        "i_station_no": a("station_no", I), "j_station_no": a("station_no", J),
        "i_code": a("station_code", I), "j_code": a("station_code", J), "j_is_hub": (a("station_code", J) == hub).astype("int8"),
        "i_event_ts": a("event_ts", I).astype(np.int64), "as_of": t.astype(np.int64),
        "target_ts": a("event_ts", J).astype(np.int64), "delay_j": a("delay", J),
    })
    r["label_delta"] = r.delay_j - a("delay", I)
    # --- FEATURES_V1
    r["delay_i"] = a("delay", I)
    r["is_origin_obs"] = a("is_origin", I)
    r["delay_trend"] = a("delay", I) - a("prev_delay", I)
    r["stops_ahead"] = r.j_station_no - r.i_station_no
    r["dist_ahead_km"] = a("dist_km", J) - a("dist_km", I)
    r["sched_run_min"] = a("sched_min", J) - a("sched_min", I)
    r["sched_min_per_km"] = r.sched_run_min / np.maximum(r.dist_ahead_km, 1)
    r["j_is_final"] = (r.j_station_no == r.train_no.map(last_stop)).astype("int8")
    r["type_code"] = a("type_code", I)
    local = pd.to_datetime(r.as_of + IST_S, unit="s")
    r["hour_ist"], r["day_of_week"] = local.dt.hour.astype("int8"), local.dt.dayofweek.astype("int8")
    r["holiday_window"] = a("holiday_window", I)
    r["recent_delay_j"] = a("recent_delay", J)
    r["mins_since_report"] = (r.as_of - r.i_event_ts) / 60
    r["overdue_min"] = np.maximum(0, r.as_of - (a("next_sched_ts", I) + a("delay", I) * 60)) / 60
    r["network_delay_60m"] = window_mean_excluding_own(
        v.event_ts.to_numpy(), v.delay.to_numpy(), v.run.to_numpy(), a("run", I), r.as_of.to_numpy(), f["network_window_min"] * 60)
    r["sched_load_j"] = a("sched_load", J)
    # --- weather at the hour containing as_of (FEATURES_V2)
    cells = {c: k for k, c in enumerate(sorted(wx.cell_id.unique()))}
    h0 = wx.hour_ts.min()
    nh = (wx.hour_ts.max() - h0) // 3600 + 1
    grid = {col: np.full((len(cells), nh), np.nan) for col in ["vis_m", "fog_hours_12h", "temp_c", "rh_pct", "wind_kmh", "precip_3h"]}
    ci, hi_ = wx.cell_id.map(cells).to_numpy(), ((wx.hour_ts - h0) // 3600).to_numpy()
    for col, g in grid.items():
        g[ci, hi_] = wx[col].to_numpy()
    r["wx_hour"] = r.as_of // 3600 * 3600
    h = ((r.wx_hour - h0) // 3600).to_numpy()
    c_i = pd.Series(a("cell_id", I)).map(cells).to_numpy()
    for feat, col in [("vis_i", "vis_m"), ("fog_hours_12h_i", "fog_hours_12h"), ("temp_i", "temp_c"),
                      ("rh_i", "rh_pct"), ("wind_i", "wind_kmh"), ("precip_3h_i", "precip_3h")]:
        r[feat] = grid[col][c_i, h]
    # min visibility over the cells of every window stop after i up to j (from the timetable, reported or not)
    route = {tr: (g.station_no.to_numpy(), g.cell_id.map(cells).to_numpy())
             for tr, g in s.drop_duplicates(["train_no", "station_no"]).groupby("train_no")}
    mva = np.full(len(r), np.nan)
    for (tr, si, sj), rows in r.groupby(["train_no", "i_station_no", "j_station_no"]).indices.items():
        sn, cc = route[tr]
        ahead = cc[(sn > si) & (sn <= sj)]
        mva[rows] = grid["vis_m"][np.ix_(ahead, h[rows])].min(axis=0)
    r["min_vis_ahead"] = mva

    assert set(FEATURES_V2) <= set(r.columns), set(FEATURES_V2) - set(r.columns)
    r["type_code"] = r.type_code.astype("category")
    return r[META + FEATURES_V2].sort_values(["train_no", "journey_date", "i_station_no", "j_station_no", "as_of"]).reset_index(drop=True)


def load_inputs():
    params = json.loads((ROOT / "config" / "params.json").read_text())
    s = pd.read_parquet(P / "stops.parquet")
    sc = pd.read_csv(ROOT / "data" / "raw" / "combined_schedule.csv", dtype={"train_no": str}, usecols=["train_no", "station_no"])
    last_stop = sc[sc.train_no.isin(set(s.train_no))].groupby("train_no").station_no.max()
    return s, last_stop, pd.read_parquet(P / "weather_hourly.parquet"), params


def main():
    s, last_stop, wx, params = load_inputs()
    r = build(s, last_stop, wx, params)
    lines = ["", "## Phase 4: build_rows.py", "", f"Rows: **{len(r):,}**.", "", "| Split | Rows | Runs |", "|---|---|---|"]
    for name in ["train", "val", "test"]:
        part = r[r.split == name].reset_index(drop=True)
        part.to_parquet(P / f"rows_{name}.parquet", index=False)
        lines.append(f"| {name} | {len(part):,} | {part.groupby(['train_no', 'journey_date']).ngroups:,} |")
        print(f"rows_{name}.parquet: {len(part):,} rows")
    miss = r[FEATURES_V2].isna().mean().mul(100).round(1)
    lines += ["", "Missing share per input (%): " + ", ".join(f"`{k}` {v}" for k, v in miss[miss > 0].items()), ""]
    card = ROOT / "reports" / "data_card.md"
    text = card.read_text(encoding="utf-8").split("\n## Phase 4")[0].rstrip() + "\n" + "\n".join(lines)
    card.write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
