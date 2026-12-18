"""Phase 4. Build training rows and V1/V2 features (design.md §5).

One row = (run, observed stop i, target stop j): i before j, both in the window, both delays valid, and
j's event time strictly after i's (so the label is in the future at as_of).
Outputs: data/processed/rows_{train,val,test}.parquet. Rebuilds are deterministic (sha256 seeds, sorted input).

Run after prepare.py and fetch_weather.py: python pipeline/build_rows.py
"""
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from fogmode.features import FEATURES_ALL  # noqa: E402

PROCESSED = ROOT / "data" / "processed"
IST = 19800


def seed_for(train_no: str, journey_date: str, i_station_no: int) -> int:
    """First 8 bytes of sha256, never Python's hash() (it changes every run)."""
    return int.from_bytes(hashlib.sha256(f"{train_no}|{journey_date}|{i_station_no}".encode()).digest()[:8], "big")


def ist_hour_ts(ts: np.ndarray) -> np.ndarray:
    """UTC epoch second at which the IST hour containing ts starts (weather_hourly's hour_ts)."""
    return ((ts + IST) // 3600) * 3600 - IST


def pair_index(st: pd.DataFrame, extra: int) -> tuple[np.ndarray, np.ndarray, int]:
    """Row positions (i, j) into st. st is sorted by run, station_no."""
    ii, jj, n_equal = [], [], 0
    valid = (st["in_window"] & st["delay"].notna()).to_numpy()
    run = st["run_id"].to_numpy()
    sno = st["station_no"].to_numpy()
    ev = st["event_ts"].to_numpy()
    hub = st["is_hub"].to_numpy()
    tno = st["train_no"].to_numpy()
    jd = st["journey_date"].dt.strftime("%Y-%m-%d").to_numpy()
    starts = np.flatnonzero(np.r_[True, run[1:] != run[:-1]])
    ends = np.r_[starts[1:], len(st)]
    for a, b in zip(starts, ends):
        w = a + np.flatnonzero(valid[a:b])
        for k, i in enumerate(w):
            later = w[k + 1:]
            ok = ev[later] > ev[i]
            n_equal += int((~ok).sum())
            later = later[ok]
            if not len(later):
                continue
            targets = list(later[hub[later]])
            others = later[~hub[later]]
            if len(others) > extra:
                rng = np.random.default_rng(seed_for(tno[i], jd[i], int(sno[i])))
                others = np.sort(rng.choice(others, size=extra, replace=False))
            targets += list(others)
            ii += [i] * len(targets)
            jj += targets
    return np.asarray(ii), np.asarray(jj), n_equal


def _key(idx: np.ndarray, ts: np.ndarray) -> np.ndarray:
    return (idx.astype(np.int64) << 32) | ts.astype(np.int64)


class WindowSums:
    """Sums over other trains' reports at one station with event_ts in [t_lo, t_hi), by binary search."""

    def __init__(self, net: pd.DataFrame):
        self.codes = pd.Index(net["station_code"].unique())
        net = net.assign(s=self.codes.get_indexer(net["station_code"])).sort_values(["s", "event_ts"])
        self.key = _key(net["s"].to_numpy(), net["event_ts"].to_numpy())
        chg = net["change"].clip(-60, 180)  # one bad report must not swing a small window
        # float64: a float32 running sum over ~3M reports loses whole minutes
        self.cs = {name: np.r_[0.0, np.cumsum(np.asarray(vals, dtype=np.float64))] for name, vals in {
            "n": np.ones(len(net)), "delay": net["delay"].clip(-120, 600).to_numpy(),
            "nc": chg.notna().to_numpy(float), "change": chg.fillna(0).to_numpy()}.items()}

    def query(self, codes: np.ndarray, t_lo: np.ndarray, t_hi: np.ndarray) -> dict:
        s = self.codes.get_indexer(codes)
        known = s >= 0
        lo = np.searchsorted(self.key, _key(np.where(known, s, 0), t_lo), "left")
        hi = np.searchsorted(self.key, _key(np.where(known, s, 0), t_hi), "left")
        return {k: np.where(known, c[hi] - c[lo], 0.0) for k, c in self.cs.items()}


def weather_lookup(weather: pd.DataFrame, col: str):
    cells = pd.Index(weather["cell_id"].unique())
    w = weather.assign(c=cells.get_indexer(weather["cell_id"])).sort_values(["c", "hour_ts"])
    key, vals = _key(w["c"].to_numpy(), w["hour_ts"].to_numpy()), w[col].to_numpy(float)

    def get(cell_ids: np.ndarray, hour_ts: np.ndarray) -> np.ndarray:
        c = cells.get_indexer(cell_ids)
        q = _key(np.where(c >= 0, c, 0), hour_ts)
        pos = np.minimum(np.searchsorted(key, q), len(key) - 1)
        return np.where((c >= 0) & (key[pos] == q), vals[pos], np.nan)
    return get


def recent_delta(r: pd.DataFrame, st: pd.DataFrame, p: dict) -> np.ndarray:
    """Mean of this train's (delay_j - delay_i) over journey dates d-10 .. d-4, both valid, at least 2 dates."""
    lo, hi = p["features"]["recent_from_days"], p["features"]["recent_to_days"]
    v = st[st["delay"].notna()]
    d0 = st["journey_date"].min()
    col = pd.Index((v["train_no"] + "|" + v["station_no"].astype(str)).unique())
    m = np.full(((st["journey_date"].max() - d0).days + 1, len(col)), np.nan)
    m[(v["journey_date"] - d0).dt.days.to_numpy(), col.get_indexer(v["train_no"] + "|" + v["station_no"].astype(str))] = v["delay"]
    ci = col.get_indexer(r["train_no"] + "|" + r["i_station_no"].astype(str))
    cj = col.get_indexer(r["train_no"] + "|" + r["j_station_no"].astype(str))
    di = (r["journey_date"] - d0).dt.days.to_numpy()
    tot, cnt = np.zeros(len(r)), np.zeros(len(r))
    for k in range(hi, lo + 1):
        ok = (di - k >= 0) & (ci >= 0) & (cj >= 0)
        x = np.full(len(r), np.nan)
        x[ok] = m[di[ok] - k, cj[ok]] - m[di[ok] - k, ci[ok]]
        tot += np.nan_to_num(x)
        cnt += ~np.isnan(x)
    return np.where(cnt >= 2, tot / np.maximum(cnt, 1), np.nan)


def last_completed(r: pd.DataFrame, st: pd.DataFrame, k_runs: int = 3, max_back: int = 10) -> tuple:
    """Mean (delay_j - delay_i) and mean delay_j over this train's last k earlier runs that had already passed
    j before as_of. Strictly causal and usually includes yesterday, unlike the d-10 .. d-4 window."""
    v = st[st["delay"].notna()]
    d0 = st["journey_date"].min()
    key = v["train_no"] + "|" + v["station_no"].astype(str)
    col = pd.Index(key.unique())
    shape = ((st["journey_date"].max() - d0).days + 1, len(col))
    md, me = np.full(shape, np.nan), np.full(shape, np.nan)
    ri, ci = (v["journey_date"] - d0).dt.days.to_numpy(), col.get_indexer(key)
    md[ri, ci], me[ri, ci] = v["delay"], v["event_ts"]
    ci = col.get_indexer(r["train_no"] + "|" + r["i_station_no"].astype(str))
    cj = col.get_indexer(r["train_no"] + "|" + r["j_station_no"].astype(str))
    di, as_of = (r["journey_date"] - d0).dt.days.to_numpy(), r["as_of_ts"].to_numpy()
    n = np.zeros(len(r)); s_delta = np.zeros(len(r)); s_dj = np.zeros(len(r))
    for k in range(1, max_back + 1):
        ok = (di - k >= 0) & (ci >= 0) & (cj >= 0) & (n < k_runs)
        dj, ev, dli = np.full(len(r), np.nan), np.full(len(r), np.nan), np.full(len(r), np.nan)
        dj[ok], ev[ok], dli[ok] = md[di[ok] - k, cj[ok]], me[di[ok] - k, cj[ok]], md[di[ok] - k, ci[ok]]
        use = ok & ~np.isnan(dj) & ~np.isnan(dli) & (ev < as_of)
        s_delta[use] += dj[use] - dli[use]
        s_dj[use] += dj[use]
        n += use
    return np.where(n >= 2, s_delta / np.maximum(n, 1), np.nan), np.where(n >= 2, s_dj / np.maximum(n, 1), np.nan)


def path_positions(r: pd.DataFrame, routes: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """(row number, position in routes) for every route stop after i up to and including j."""
    routes = routes.sort_values(["train_no", "station_no"]).reset_index(drop=True)
    first = routes.groupby("train_no").head(1)
    start = pd.Series(first.index.to_numpy(), index=first["train_no"])
    nos = routes.groupby("train_no")["station_no"]
    assert (nos.min() == 1).all() and (nos.max() == nos.count()).all(), "station_no must run 1..n per train"
    length = (r["j_station_no"] - r["i_station_no"]).to_numpy()
    rows = np.repeat(np.arange(len(r)), length)
    base = np.repeat(r["train_no"].map(start).to_numpy() + r["i_station_no"].to_numpy(), length)
    step = np.arange(len(rows)) - np.repeat(np.cumsum(length) - length, length)
    return rows, base + step  # position of station_no i+1+step (0-based list of 1-based station_no)


def add_extra(r, I, J, st, p, net, routes, stations, weather) -> None:
    """The candidate groups of design.md §5.3, in place. Every input has a source time <= as_of."""
    as_of = r["as_of_ts"].to_numpy()
    r["recent_delta_ij"] = recent_delta(r, st, p)
    r["recent_delay_i"] = I["recent_delay"].to_numpy()
    r["last3_delta_ij"], r["last3_delay_j"] = last_completed(r, st)
    for c in ("max_delay_so_far", "origin_delay", "delay_trend_3", "n_missing_before"):
        r[c] = I[c].to_numpy()
    r["dwell_ahead_min"] = ((J["cum_halt_min"] - J["halt_min"]) - I["cum_halt_min"]).to_numpy()
    r["j_sched_hour"] = (((J["sched_ts"] + IST) // 3600) % 24).astype("int8").to_numpy()
    r["route_frac_i"] = (I["distance_km"] / I["route_len_km"]).to_numpy()
    if stations is not None:
        s = stations.set_index("station_code")
        r["j_zone"] = J["station_code"].map(s["station_zone"]).astype("category").to_numpy()
        r["j_traffic"] = J["station_code"].map(s["station_traffic"]).to_numpy()
    lookback = p["features"]["network_lookback_min"] * 60
    if net is not None:
        ws = WindowSums(net)
        q = ws.query(J["station_code"].to_numpy(), as_of - lookback, as_of)
        r["j_others_n_2h"] = q["n"]
        r["j_others_delay_2h"] = np.where(q["n"] > 0, q["delay"] / np.maximum(q["n"], 1), np.nan)
        r["j_others_change_2h"] = np.where(q["nc"] > 0, q["change"] / np.maximum(q["nc"], 1), np.nan)
        # Corridor-wide regime: mean delay change of every report in the window over the last 24 h
        allw = WindowSums(net.assign(station_code="ALL"))
        q = allw.query(np.full(len(r), "ALL"), as_of - 86400, as_of)
        r["corridor_change_24h"] = np.where(q["nc"] > 0, q["change"] / np.maximum(q["nc"], 1), np.nan)
        r["corridor_delay_24h"] = np.where(q["n"] > 0, q["delay"] / np.maximum(q["n"], 1), np.nan)
    if routes is not None:
        rows, pos = path_positions(r, routes)
        codes, cells = routes.sort_values(["train_no", "station_no"])[["station_code", "cell_id"]].to_numpy().T
        if net is not None:
            q = ws.query(codes[pos], as_of[rows] - lookback, as_of[rows])
            n = np.bincount(rows, q["n"], len(r))
            nc, ch = np.bincount(rows, q["nc"], len(r)), np.bincount(rows, q["change"], len(r))
            r["path_others_n_2h"] = n
            r["path_others_change_2h"] = np.where(nc > 0, ch / np.maximum(nc, 1), np.nan)
        if weather is not None:
            fog = weather_lookup(weather, "fog_proxy")(cells[pos], ist_hour_ts(as_of)[rows])
            have = ~np.isnan(fog)
            r["fog_frac_path_now"] = np.bincount(rows, np.nan_to_num(fog), len(r)) / np.maximum(
                np.bincount(rows, have.astype(float), len(r)), 1)
            r.loc[np.bincount(rows, have.astype(float), len(r)) == 0, "fog_frac_path_now"] = np.nan
    if weather is not None:
        r["fog_hours_12h_j"] = weather_lookup(weather, "fog_hours_12h")(J["cell_id"].to_numpy(), ist_hour_ts(as_of))


def run_state(st: pd.DataFrame) -> None:
    """Per-stop facts about the run so far (only this stop and earlier ones), in place."""
    v = st[st["delay"].notna()]
    g = v.groupby("run_id")["delay"]
    st["max_delay_so_far"] = g.cummax().reindex(st.index)
    st["delay_trend_3"] = (v["delay"] - g.shift(3)).reindex(st.index)
    st["n_missing_before"] = st["station_no"] - 1 - v.groupby("run_id").cumcount().reindex(st.index)
    origin = v[v["is_origin"]].set_index("run_id")["delay"]
    st["origin_delay"] = st["run_id"].map(origin)


def build(st: pd.DataFrame, weather: pd.DataFrame | None, p: dict, net=None, routes=None,
          stations=None) -> tuple[pd.DataFrame, dict]:
    st = st.sort_values(["run_id", "station_no"]).reset_index(drop=True)
    run_state(st)
    # Previous stop with a valid delay, anywhere on the route (also outside the window)
    v = st[st["delay"].notna()]
    st["prev_delay"] = v.groupby("run_id")["delay"].shift(1).reindex(st.index)
    st["prev_event_ts"] = v.groupby("run_id")["event_ts"].shift(1).reindex(st.index)

    i, j, n_equal = pair_index(st, p["features"]["extra_targets_per_obs"])
    I, J = st.iloc[i].reset_index(drop=True), st.iloc[j].reset_index(drop=True)
    as_of = I["event_ts"].astype("int64").to_numpy()
    local = pd.to_datetime(as_of + IST, unit="s")
    r = pd.DataFrame({
        "run_id": I["run_id"], "train_no": I["train_no"], "journey_date": I["journey_date"], "split": I["split"],
        "i_station_no": I["station_no"], "j_station_no": J["station_no"],
        "i_code": I["station_code"], "j_code": J["station_code"], "j_is_hub": J["is_hub"],
        "as_of_ts": as_of, "target_ts": J["event_ts"].astype("int64"), "prev_event_ts": I["prev_event_ts"],
        # V1 (design.md §5.2)
        "delay_i": I["delay"], "is_origin_obs": I["is_origin"].astype("int8"),
        "delay_trend": I["delay"] - I["prev_delay"],
        "stops_ahead": J["station_no"] - I["station_no"],
        "dist_ahead_km": J["distance_km"] - I["distance_km"],
        "sched_run_min": (J["sched_ts"] - I["sched_ts"]) / 60.0,
        "j_is_final": J["is_final"].astype("int8"),
        "type_code": I["type_code"].astype("category"),
        "hour_ist": local.hour.astype("int8"), "day_of_week": local.dayofweek.astype("int8"),
        "holiday_window": I["holiday_window"], "recent_delay_j": J["recent_delay"],
        "label_delta": J["delay"] - I["delay"], "delay_j": J["delay"],
    })
    r["sched_min_per_km"] = r["sched_run_min"] / np.maximum(r["dist_ahead_km"], 1)
    add_extra(r, I, J, st, p, net, routes, stations, weather)
    stats = {"rows": len(r), "targets dropped (same event time as i)": n_equal}
    if weather is not None:
        hr = ist_hour_ts(as_of)
        wi = weather.rename(columns={"temperature_2m": "temp_i", "relative_humidity_2m": "rh_i",
                                     "wind_speed_10m": "wind_i", "precip_3h": "precip_3h_i",
                                     "fog_hours_12h": "fog_hours_12h_i"})
        wi = wi[["cell_id", "hour_ts", "temp_i", "rh_i", "wind_i", "precip_3h_i", "fog_hours_12h_i"]]
        r["weather_hour_ts"] = hr
        r["i_cell"] = I["cell_id"].to_numpy()
        r["j_cell"] = J["cell_id"].to_numpy()
        r = r.merge(wi.rename(columns={"cell_id": "i_cell", "hour_ts": "weather_hour_ts"}),
                    on=["i_cell", "weather_hour_ts"], how="left")
        # fog at j's cell *now* (the as_of hour), not when the train gets there
        wj = weather[["cell_id", "hour_ts", "fog_proxy"]].rename(
            columns={"cell_id": "j_cell", "hour_ts": "weather_hour_ts", "fog_proxy": "fog_j_now"})
        r = r.merge(wj, on=["j_cell", "weather_hour_ts"], how="left")
        stats["rows missing weather"] = int(r["temp_i"].isna().sum())
    r = r.sort_values(["run_id", "i_station_no", "j_station_no"]).reset_index(drop=True)
    return r, stats


def main() -> int:
    p = json.loads((ROOT / "config" / "params.json").read_text(encoding="utf-8"))
    st = pd.read_parquet(PROCESSED / "stops.parquet")
    wpath = PROCESSED / "weather_hourly.parquet"
    weather = pd.read_parquet(wpath) if wpath.exists() else None
    if weather is None:
        print("weather_hourly.parquet missing: building without weather columns (run fetch_weather.py)")
    rows, stats = build(st, weather, p, net=pd.read_parquet(PROCESSED / "reports.parquet"),
                        routes=pd.read_parquet(PROCESSED / "routes.parquet"),
                        stations=pd.read_parquet(PROCESSED / "stations.parquet"))
    missing = [c for c in FEATURES_ALL if c not in rows.columns]
    if weather is not None and missing:
        raise RuntimeError(f"features missing from rows: {missing}")
    for s in ("train", "val", "test"):
        part = rows[rows["split"] == s]
        part.to_parquet(PROCESSED / f"rows_{s}.parquet", index=False)
        stats[f"{s}: rows / hub-target rows / runs"] = (
            f"{len(part)} / {int(part['j_is_hub'].sum())} / {part['run_id'].nunique()}")
    stats["missing share per feature (train), where > 0"] = {
        c: round(float(v), 4) for c, v in rows.loc[rows["split"] == "train", FEATURES_ALL].isna().mean().items() if v > 0}
    stats["label_delta quantiles q10/q50/q90 (train)"] = rows.loc[rows["split"] == "train", "label_delta"] \
        .quantile([.1, .5, .9]).round(1).tolist()
    print(json.dumps(stats, indent=1))
    card = ROOT / "reports" / "data_card.md"
    text = card.read_text(encoding="utf-8").split("\n## Training rows")[0]
    lines = ["", "## Training rows (pipeline/build_rows.py)", "", "| Item | Value |", "|---|---|"]
    card.write_text(text.rstrip("\n") + "\n" + "\n".join(lines + [f"| {k} | {v} |" for k, v in stats.items()]) + "\n",
                    encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
