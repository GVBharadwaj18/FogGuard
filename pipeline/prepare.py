"""Phase 2. Clean, align and join the raw data (design.md §4, steps 1-6 and 8-10).

Step 7 (weather) is pipeline/fetch_weather.py, which reads the stations.parquet written here.
Outputs: data/processed/stops.parquet, stations.parquet; the "Preparation" section of reports/data_card.md.

Run: python pipeline/check_raw.py && python pipeline/prepare.py
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pipeline.check_raw import RAW, REPORTS, delay_parquet  # noqa: E402

PROCESSED = ROOT / "data" / "processed"
IST_OFFSET_SEC = 19800


def load_params() -> dict:
    return json.loads((ROOT / "config" / "params.json").read_text(encoding="utf-8"))


def hhmm_to_min(s: pd.Series) -> pd.Series:
    hh, mm = s.str[:2].astype(float), s.str[3:5].astype(float)
    return hh * 60 + mm


def load_schedule(stats: dict) -> pd.DataFrame:
    """Step 1-2: schedule with scheduled minutes from the journey date's midnight (IST)."""
    s = pd.read_csv(RAW / "combined_schedule.csv", dtype=str, keep_default_na=False, na_values=[""])
    s["station_no"] = s["station_no"].astype(int)
    s["distance_km"] = s["distance_from_origin"].astype(float)
    arr = (s["arrival_day"].astype(float) - 1) * 1440 + hhmm_to_min(s["arrival_time"])
    dep = (s["departure_day"].astype(float) - 1) * 1440 + hhmm_to_min(s["departure_time"])
    s = s.sort_values(["train_no", "station_no"]).reset_index(drop=True)
    first = s["station_no"] == s.groupby("train_no")["station_no"].transform("min")
    # The origin's report is its departure delay; every later stop's is its arrival delay (design.md §2, D1)
    s["sched_min"] = np.where(first, dep, arr.fillna(dep))
    s["is_origin"] = first
    s["is_final"] = s["station_no"] == s.groupby("train_no")["station_no"].transform("max")
    # Scheduled halt at each stop (time the timetable lets a late train win back), and its running total
    s["halt_min"] = (dep - arr).fillna(0).clip(lower=0)
    s["cum_halt_min"] = s.groupby("train_no")["halt_min"].cumsum()
    s["route_len_km"] = s.groupby("train_no")["distance_km"].transform("max")
    bad = s.groupby("train_no")["sched_min"].apply(lambda v: bool(v.isna().any() or (v.diff().dropna() < 0).any()))
    bad |= s.duplicated(["train_no", "station_no"]).groupby(s["train_no"]).any()
    bad |= (dep < arr).groupby(s["train_no"]).any()
    stats["schedule trains excluded (duplicate stop, missing or decreasing times)"] = int(bad.sum())
    return s[~s["train_no"].map(bad)].rename(columns={"station_name": "station_code"})


def candidate_trains(sched: pd.DataFrame, p: dict, stats: dict) -> tuple[list, pd.DataFrame]:
    """Section 3, rule 1 without the 200-date rule (that needs the delays)."""
    det = pd.read_csv(RAW / "train_details.csv", dtype=str, keep_default_na=False, na_values=[""])
    det["train_no"] = det["train_no"].str.zfill(5)
    det = det[~det["train_no"].duplicated(keep=False)]
    hub = p["scope"]["hub"]
    at_hub = set(sched.loc[sched["station_code"] == hub, "train_no"])
    first_ok = {t for t in sched["train_no"].unique() if t[0] in p["scope"]["train_no_first_digits"]}
    cands = sorted(at_hub & first_ok & set(det["train_no"]))
    stats["candidate trains (first digit, unique in train_details, stop at hub, clean schedule)"] = len(cands)
    return cands, det.set_index("train_no")


def load_delays(trains: list) -> pd.DataFrame:
    t = pq.read_table(delay_parquet(), filters=[("train_no", "in", trains)])
    d = t.to_pandas()
    d["journey_date"] = pd.to_datetime(d["date"])
    return d.drop(columns="date")


def align(d: pd.DataFrame, sched: pd.DataFrame, stats: dict) -> pd.DataFrame:
    """Step 3: match delay rows to the schedule on (train_no, station_no), falling back to a unique name."""
    key = sched[["train_no", "station_no", "station_code"]]
    # Some delay rows still carry the pre-rename code (JAIS, KCJ, FTG all year). Map old -> new, but only for
    # old codes the schedule never uses itself, so a live station code is never rewritten.
    ren = pd.read_csv(ROOT / "config" / "station_renames.csv", dtype=str)
    ren = ren[~ren["old_code"].isin(set(key["station_code"]))].set_index("old_code")["new_code"]
    renamed = d["station_name"].isin(ren.index)
    stats["delay rows with a pre-rename station code, mapped"] = int(renamed.sum())
    d = d.assign(station_name=d["station_name"].where(~renamed, d["station_name"].map(ren)))
    m = d.merge(key, on=["train_no", "station_no"], how="left")
    exact = m["station_code"] == m["station_name"]
    uniq = key[~key.duplicated(["train_no", "station_code"], keep=False)]
    by_name = m.loc[~exact, ["train_no", "station_name"]].merge(
        uniq.rename(columns={"station_code": "station_name", "station_no": "fixed_no"}),
        on=["train_no", "station_name"], how="left")["fixed_no"].to_numpy()
    m.loc[~exact, "station_no"] = by_name
    fixed = ~exact & ~np.isnan(m["station_no"].where(~exact, np.nan).to_numpy(dtype=float))
    n = len(m)
    stats["alignment: exact / fixed by name / dropped"] = (
        f"{exact.mean():.2%} / {fixed.sum() / n:.2%} / {(~exact & ~fixed).sum() / n:.2%}")
    m = m[exact | fixed].copy()
    m["station_no"] = m["station_no"].astype(int)
    before = len(m)
    m = m.drop_duplicates(["journey_date", "train_no", "station_no"], keep="first")  # step 4: keep the first
    stats["duplicate (date, train, station_no) after alignment, dropped"] = before - len(m)
    return m[["train_no", "journey_date", "station_no", "delay"]]


def order_fix(st: pd.DataFrame, stats: dict) -> pd.DataFrame:
    """Event times must not go backwards along a run. 1 offending stop -> its delay is emptied; more -> run excluded."""
    v = st[st["delay"].notna()].sort_values(["run_id", "station_no"])
    prev = v.groupby("run_id")["event_ts"].shift(1)
    viol = v[v["event_ts"] < prev]
    nviol = viol.groupby("run_id").size()
    drop_runs = set(nviol[nviol > 1].index)
    blank = []
    for rid in nviol[nviol == 1].index:
        g = v[v["run_id"] == rid]
        ts, idx = g["event_ts"].to_numpy(), g.index.to_numpy()
        k = int(np.flatnonzero(ts[1:] < ts[:-1])[0]) + 1  # the later stop of the backwards pair
        for cand in (k, k - 1):  # blank whichever one leaves the run in order
            rest = np.delete(ts, cand)
            if (np.diff(rest) >= 0).all():
                blank.append(idx[cand])
                break
        else:
            drop_runs.add(rid)
    n_runs = st["run_id"].nunique()
    stats["runs with event times out of order: none / 1 stop emptied / excluded"] = (
        f"{1 - len(nviol) / n_runs:.2%} / {len(blank) / n_runs:.2%} / {len(drop_runs) / n_runs:.2%}")
    st.loc[blank, ["delay", "event_ts"]] = np.nan
    return st[~st["run_id"].isin(drop_runs)]


def network_reports(sched: pd.DataFrame, window_codes: set, p: dict, stats: dict) -> pd.DataFrame:
    """Reports of every train that stops at a window station, kept at window stations (design.md §5.2, network).

    Same cleaning as the scope trains, done in batches of trains so the 11M source rows never sit in memory
    at once. `change` = this report's delay minus the same run's previous valid delay (anywhere on its route).
    """
    trains = sorted(sched.loc[sched["station_code"].isin(window_codes), "train_no"].unique())
    parts, n_rows = [], 0
    for k in range(0, len(trains), 250):
        batch = trains[k:k + 250]
        d = align(load_delays(batch), sched[sched["train_no"].isin(batch)], {})
        d = d[d["delay"].between(p["clean"]["delay_min"], p["clean"]["delay_max"])]
        d = d.merge(sched[["train_no", "station_no", "station_code", "sched_min"]], on=["train_no", "station_no"])
        midnight_utc = d["journey_date"].astype("int64") // 10**9 - IST_OFFSET_SEC
        d["event_ts"] = (midnight_utc + d["sched_min"] * 60 + d["delay"] * 60).astype("int64")
        d = d.sort_values(["train_no", "journey_date", "station_no"])
        run = [d["train_no"], d["journey_date"]]
        d["change"] = d["delay"] - d.groupby(run)["delay"].shift(1)
        nxt = d.groupby(run)["delay"].shift(-1)
        bad = (d["event_ts"] < d.groupby(run)["event_ts"].cummax().groupby(run).shift(1))  # goes backwards
        bad |= (d["change"] > p["clean"]["last_stop_jump_max"]) & nxt.isna()            # unconfirmed last spike
        n_rows += len(d)
        d = d[~bad & d["station_code"].isin(window_codes)]
        parts.append(d[["train_no", "station_code", "event_ts", "delay", "change"]])
    out = pd.concat(parts, ignore_index=True).sort_values(["station_code", "event_ts"]).reset_index(drop=True)
    stats["network: trains / valid rows read / reports kept at window stations"] = f"{len(trains)} / {n_rows} / {len(out)}"
    return out


def recent_delay(st: pd.DataFrame, p: dict) -> pd.Series:
    """Step 9: mean delay of this train at this stop over journey dates d-10 .. d-4 (at least 2 values)."""
    lo, hi = p["features"]["recent_from_days"], p["features"]["recent_to_days"]
    piv = st.pivot_table(index="journey_date", columns=["train_no", "station_no"], values="delay", aggfunc="first")
    piv = piv.reindex(pd.date_range(piv.index.min(), piv.index.max(), freq="D"))
    window = lo - hi + 1
    shifted = piv.shift(hi)
    mean = shifted.rolling(window, min_periods=2).mean()
    out = mean.stack(["train_no", "station_no"], future_stack=True).rename("recent_delay").reset_index()
    out = out.rename(columns={"level_0": "journey_date"})
    return st.merge(out, on=["journey_date", "train_no", "station_no"], how="left")["recent_delay"].to_numpy()


def coordinates(codes: pd.DataFrame, stats: dict) -> pd.DataFrame:
    """Step 6: datameet coordinates, via the renames table, else the nearest station on the same route."""
    feats = json.loads((RAW / "stations.json").read_text(encoding="utf-8"))["features"]
    pos = {f["properties"]["code"]: f["geometry"]["coordinates"] for f in feats if f.get("geometry")}
    ren = pd.read_csv(ROOT / "config" / "station_renames.csv", dtype=str).set_index("new_code")["old_code"].to_dict()
    rows = []
    for code in codes["station_code"].unique():
        src, c = "own", pos.get(code)
        if c is None and code in ren:
            src, c = "rename", pos.get(ren[code])
        rows.append({"station_code": code, "lon": c[0] if c else np.nan, "lat": c[1] if c else np.nan,
                     "coord_source": src if c else None})
    stn = pd.DataFrame(rows)
    missing = stn.loc[stn["lat"].isna(), "station_code"]
    for code in missing:  # nearest stop with coordinates on any route through it, by distance along that route
        best = None
        for t, g in codes[codes["station_code"] == code].groupby("train_no"):
            route = codes[codes["train_no"] == t].merge(stn.dropna(subset=["lat"]), on="station_code")
            if len(route):
                dist0 = g["distance_km"].iloc[0]
                r = route.iloc[(route["distance_km"] - dist0).abs().argmin()]
                gap = abs(r["distance_km"] - dist0)
                if best is None or gap < best[0]:
                    best = (gap, r["lat"], r["lon"])
        if best:
            stn.loc[stn["station_code"] == code, ["lat", "lon", "coord_source"]] = [best[1], best[2], "nearest_on_route"]
    stats["station coordinates: own / rename / nearest on route / none"] = " / ".join(
        str(int((stn["coord_source"] == s).sum())) for s in ("own", "rename", "nearest_on_route")) + \
        f" / {int(stn['lat'].isna().sum())}"
    stn["cell_id"] = [f"{round(a * 4) / 4:.2f}_{round(o * 4) / 4:.2f}" if a == a else None
                      for a, o in zip(stn["lat"], stn["lon"])]
    names = pd.read_csv(RAW / "station_full_names.csv", dtype=str, keep_default_na=False, na_values=[""])
    names = names.drop_duplicates("station_name").rename(columns={"station_name": "station_code"})
    return stn.merge(names[["station_code", "station_full_name", "station_zone"]], on="station_code", how="left")


def main() -> int:
    p = load_params()
    stats: dict = {}
    sched = load_schedule(stats)
    cands, det = candidate_trains(sched, p, stats)
    sched_all = sched
    traffic = sched.groupby("station_code")["train_no"].nunique().rename("station_traffic")
    sched = sched[sched["train_no"].isin(cands)].copy()
    hub_km = sched[sched["station_code"] == p["scope"]["hub"]].groupby("train_no")["distance_km"].first()
    sched["in_window"] = (sched["distance_km"] - sched["train_no"].map(hub_km)).abs() <= p["scope"]["window_km"]
    sched["is_hub"] = sched["station_code"] == p["scope"]["hub"]

    d = load_delays(cands)
    stats["delay rows for candidate trains"] = len(d)
    d = align(d, sched, stats)
    bad = d["delay"].notna() & ~d["delay"].between(p["clean"]["delay_min"], p["clean"]["delay_max"])
    stats["delays outside the valid range, set empty"] = int(bad.sum())
    d.loc[bad, "delay"] = np.nan

    st = d.merge(sched[["train_no", "station_no", "station_code", "distance_km", "sched_min", "is_origin", "is_final",
                        "in_window", "is_hub", "halt_min", "cum_halt_min", "route_len_km"]],
                 on=["train_no", "station_no"], how="inner")
    st["run_id"] = st["train_no"] + "|" + st["journey_date"].dt.strftime("%Y-%m-%d")
    midnight_utc = st["journey_date"].astype("int64") // 10**9 - IST_OFFSET_SEC
    st["sched_ts"] = (midnight_utc + st["sched_min"] * 60).astype("int64")
    st["event_ts"] = st["sched_ts"] + st["delay"] * 60  # step 5: when the train passed this stop
    st = order_fix(st, stats)
    # A run's last reported delay can't be checked against a later stop. Jumps of more than 300 min there are
    # ~9x more common than anywhere else on the route, so they are taken as recording errors (design.md §4).
    v = st[st["delay"].notna()].sort_values(["run_id", "station_no"])
    g = v.groupby("run_id")["delay"]
    spike = (v["delay"] - g.shift(1) > p["clean"]["last_stop_jump_max"]) & g.shift(-1).isna()
    stats["last reported delays > 300 min above the previous stop, set empty"] = int(spike.sum())
    st.loc[spike[spike].index, ["delay", "event_ts"]] = np.nan

    # Section 3, rules 1 (200 dates) and 3 (run coverage)
    train_end = pd.Timestamp(p["split"]["train"][1])
    win_valid = st[st["in_window"] & st["delay"].notna()]
    dates = win_valid[win_valid["journey_date"] <= train_end].groupby("train_no")["journey_date"].nunique()
    scope = sorted(dates[dates >= p["scope"]["min_train_dates"]].index)
    stats["scope trains (also >= 200 training dates)"] = len(scope)
    st = st[st["train_no"].isin(scope)]
    n_win = sched[sched["in_window"]].groupby("train_no").size()
    cov = st[st["in_window"]].groupby("run_id")["delay"].count() / st[st["in_window"]].groupby("run_id")["train_no"].first().map(n_win)
    keep = cov[cov >= p["scope"]["min_run_coverage"]].index
    stats["runs: total / kept (>= 50% of window stops valid)"] = f"{st['run_id'].nunique()} / {len(keep)}"
    st = st[st["run_id"].isin(keep)].copy()

    split = pd.Series("test", index=st.index)
    for name in ("val", "train"):
        lo, hi = (pd.Timestamp(x) for x in p["split"][name])
        split[st["journey_date"].between(lo, hi)] = name
    st["split"] = split
    st["type_code"] = st["train_no"].map(det["type_code"])

    hol = pd.to_datetime(pd.read_csv(ROOT / "config" / "holidays.csv")["date"])
    w = p["features"]["holiday_window_days"]
    near = {h + pd.Timedelta(days=k) for h in hol for k in range(-w, w + 1)}
    st["holiday_window"] = st["journey_date"].isin(near).astype("int8")
    st = st.sort_values(["train_no", "journey_date", "station_no"]).reset_index(drop=True)
    st["recent_delay"] = recent_delay(st, p)

    stn = coordinates(sched[sched["train_no"].isin(scope)][["train_no", "station_code", "distance_km"]], stats)
    st = st.merge(stn[["station_code", "cell_id"]], on="station_code", how="left")
    stn["in_window"] = stn["station_code"].isin(st.loc[st["in_window"], "station_code"])
    stn = stn.merge(traffic, left_on="station_code", right_index=True, how="left")
    net = network_reports(sched_all, set(stn.loc[stn["in_window"], "station_code"]), p, stats)

    PROCESSED.mkdir(parents=True, exist_ok=True)
    cols = ["run_id", "train_no", "journey_date", "split", "type_code", "station_no", "station_code", "cell_id",
            "distance_km", "is_origin", "is_final", "in_window", "is_hub", "sched_ts", "delay", "event_ts",
            "holiday_window", "recent_delay", "halt_min", "cum_halt_min", "route_len_km"]
    st[cols].to_parquet(PROCESSED / "stops.parquet", index=False)
    net.to_parquet(PROCESSED / "reports.parquet", index=False)
    # Full stop list per scope train (the path between i and j includes stops with no report)
    routes = sched[sched["train_no"].isin(scope)][["train_no", "station_no", "station_code"]]
    routes.merge(stn[["station_code", "cell_id"]], on="station_code", how="left") \
        .sort_values(["train_no", "station_no"]).to_parquet(PROCESSED / "routes.parquet", index=False)
    stn.to_parquet(PROCESSED / "stations.parquet", index=False)

    win = st[st["in_window"]]
    stats["stations in window"] = win["station_code"].nunique()
    stats["train-stops in window"] = int(sched[sched["in_window"] & sched["train_no"].isin(scope)].shape[0])
    for s in ("train", "val", "test"):
        part = st[st["split"] == s]
        hub = part[part["is_hub"]]["delay"]
        stats[f"{s}: runs / stop rows / hub delays / median hub delay (min)"] = (
            f"{part['run_id'].nunique()} / {len(part)} / {hub.notna().sum()} / {hub.median():.0f}")
    stats["stops with valid delay"] = f"{st['delay'].notna().mean():.2%}"
    stats["recent_delay filled (in window)"] = f"{win['recent_delay'].notna().mean():.2%}"
    write_card(stats)
    print(json.dumps(stats, indent=1))
    return 0


def write_card(stats: dict) -> None:
    card = REPORTS / "data_card.md"
    head = card.read_text(encoding="utf-8").split("\n## Preparation")[0] if card.exists() else "# Data card\n"
    lines = ["", "## Preparation (pipeline/prepare.py)", "", "| Step | Result |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in stats.items()]
    card.write_text(head.rstrip("\n") + "\n" + "\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
