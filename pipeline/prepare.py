"""Phase 2. Clean, align and combine all sources (design.md §4, steps 1-10).

Inputs : data/raw/* (Kaggle delay data, stations.json), config/* (params, holidays, station renames), Open-Meteo weather.
Outputs: data/processed/stops.parquet       one row per run and window stop, everything combined
         data/processed/stations.parquet    station coordinates and weather cell
         data/processed/weather_hourly.parquet
         a "Phase 2" section in reports/data_card.md
Run: python pipeline/prepare.py
"""
import json
import pathlib

import numpy as np
import pandas as pd

from fetch_weather import cell_id, fetch_all

ROOT = pathlib.Path(__file__).resolve().parents[1]
RAW, OUT, CONFIG = ROOT / "data" / "raw", ROOT / "data" / "processed", ROOT / "config"
IST = pd.Timedelta(hours=5, minutes=30)
counts = {}  # everything dropped or kept, for the data card


def note(key, value):
    counts[key] = value
    print(f"  {key}: {value:,}" if isinstance(value, (int, np.integer)) else f"  {key}: {value}")


def load(params):
    """Step 1: load, pad train_details.train_no, keep candidate trains."""
    scope = params["scope"]
    td = pd.read_csv(RAW / "train_details.csv", dtype=str)
    td["train_no"] = td.train_no.str.zfill(5)  # train_details drops leading zeros; the other files don't
    td = td[~td.train_no.duplicated(keep=False)]  # 272 duplicated numbers: excluded (design §2)
    sc = pd.read_csv(RAW / "combined_schedule.csv", dtype={"train_no": str, "station_name": str})
    hub = set(sc.train_no[sc.station_name == scope["hub"]])
    cand = {t for t in hub if t[0] in scope["train_no_first_digits"] and t in set(td.train_no)}
    note("candidate trains (first digit, unique in train_details, stop at hub)", len(cand))
    chunks = pd.read_csv(RAW / "combined_delay.csv", dtype={"train_no": str, "station_name": str, "date": str},
                         chunksize=4_000_000)
    d = pd.concat(c[c.train_no.isin(cand)] for c in chunks)
    # Some delay rows still use a station's pre-rename code (e.g. JAIS for GUGD). Map old -> new per train: only when
    # that train's own timetable uses the new code and not the old one (2 trains still list JAIS, KCJ, FTG themselves).
    ren = pd.read_csv(CONFIG / "station_renames.csv", dtype=str)
    new_of = dict(zip(ren.old_code, ren.new_code))
    stops = set(zip(sc.train_no, sc.station_name))
    new = d.station_name.map(new_of)
    old = new.notna() & pd.Series([(t, n) in stops and (t, o) not in stops
                                   for t, o, n in zip(d.train_no, d.station_name, new)], index=d.index)
    note("delay rows using a pre-rename station code (mapped to the new code)", int(old.sum()))
    d.loc[old, "station_name"] = new[old]
    return td, sc[sc.train_no.isin(cand)].copy(), d


def schedule(sc):
    """Step 2: minutes from journey start; drop trains with duplicate stops or times going backwards."""
    def mins(day, hhmm):
        hm = hhmm.str.split(":", expand=True).astype(float)
        return (day.astype(float) - 1) * 1440 + hm[0] * 60 + hm[1]
    sc = sc.sort_values(["train_no", "station_no"]).copy()
    sc["arr_min"] = mins(sc.arrival_day, sc.arrival_time.fillna("nan:nan"))
    sc["dep_min"] = mins(sc.departure_day, sc.departure_time.fillna("nan:nan"))
    sc["sched_min"] = sc.arr_min.fillna(sc.dep_min)  # origin has no arrival: use departure (design §4 step 2)
    sc["dist_km"] = sc.distance_from_origin.astype(float)
    bad = sc.groupby("train_no").agg(dup=("station_no", lambda s: s.duplicated().any()),
                                     back=("sched_min", lambda s: (s.diff() < 0).any()))
    bad = set(bad.index[bad.dup | bad.back])
    note("trains dropped: duplicate stops or schedule going backwards", len(bad))
    return sc[~sc.train_no.isin(bad)]


def align(d, sc):
    """Step 3: match delay rows to schedule stops (exact, else unique name in the train's schedule, else drop)."""
    key = sc.set_index(["train_no", "station_no"]).station_name
    exact = key.reindex(pd.MultiIndex.from_arrays([d.train_no, d.station_no])).to_numpy() == d.station_name.to_numpy()
    by_name = sc.groupby(["train_no", "station_name"]).station_no.agg(["count", "first"])
    m = by_name.reindex(pd.MultiIndex.from_arrays([d.train_no, d.station_name]))
    fixable = ~exact & (m["count"].to_numpy() == 1)
    d = d.copy()
    d.loc[fixable, "station_no"] = m["first"].to_numpy()[fixable]
    note("delay rows aligned exactly", int(exact.sum()))
    note("delay rows aligned by station name", int(fixable.sum()))
    note("delay rows dropped (no unique match)", int((~exact & ~fixable).sum()))
    return d[exact | fixable].astype({"station_no": int})


def clean_and_scope(d, sc, params):
    """Steps 4 + Section 3: clean delays, keep the window, the scope trains and the well-covered runs."""
    c, scope = params["clean"], params["scope"]
    bad = (d.delay < c["delay_min"]) | (d.delay > c["delay_max"])
    note("delays outside [-120, 1440] set to empty", int(bad.sum()))
    d.loc[bad, "delay"] = np.nan
    dup = d.duplicated(["date", "train_no", "station_no"])
    note("duplicate (date, train, stop) rows dropped", int(dup.sum()))
    d = d[~dup].rename(columns={"date": "journey_date"}).drop(columns="station_name")

    hub_km = sc[sc.station_name == scope["hub"]].set_index("train_no").dist_km
    sc = sc[(sc.dist_km - sc.train_no.map(hub_km)).abs() <= scope["window_km"]]
    # every window stop of every run, so missing reports stay visible as empty delays
    runs = d[["train_no", "journey_date"]].drop_duplicates()
    s = runs.merge(sc[["train_no", "station_no", "station_name", "dist_km", "sched_min", "dep_min", "arr_min"]], on="train_no")
    s = s.merge(d, on=["train_no", "journey_date", "station_no"], how="left")

    train_end = params["split"]["train"][1]
    ok = s[s.delay.notna() & (s.journey_date <= train_end)].groupby("train_no").journey_date.nunique()
    keep = set(ok[ok >= scope["min_train_dates"]].index)
    note("scope trains (>= 200 journey dates with a valid window delay before 2026)", len(keep))
    s = s[s.train_no.isin(keep)]
    cover = s.groupby(["train_no", "journey_date"]).delay.apply(lambda x: x.notna().mean())
    thin = cover[cover < scope["min_run_coverage"]].index
    note("runs dropped: under 50% of window stops reported (incl. not run)", len(thin))
    s = s.set_index(["train_no", "journey_date"]).drop(index=thin).reset_index()
    note("runs kept", s.groupby(["train_no", "journey_date"]).ngroups)
    return s


def zero_placeholders(s, c):
    """Exactly-0 delays sandwiched between late reports are scraping placeholders, not real on-time running.

    A block of consecutive exactly-0 delays is set to empty when the report before it is >= `zero_before_min` late and
    the report after it is >= `zero_after_min` late (e.g. 115 -> 0, 0, 0 -> 26). Late -> 0 -> on time is kept: that is
    a real recovery into timetable slack.
    """
    v = s[s.delay.notna()]
    run = v.train_no + v.journey_date
    zero = v.delay == 0
    block = ((zero != zero.shift()) | (run != run.shift())).cumsum()
    before, after = v.delay.shift(), v.delay.shift(-1)
    same_before, same_after = run == run.shift(), run == run.shift(-1)
    b = pd.DataFrame({"block": block, "zero": zero, "before": before.where(same_before), "after": after.where(same_after)})
    first = b.groupby("block").before.transform("first")
    last = b.groupby("block").after.transform("last")
    fake = b.zero & (first >= c["zero_before_min"]) & (last >= c["zero_after_min"])
    s.loc[fake[fake].index, "delay"] = np.nan
    note("placeholder zeros set to empty (late -> 0 -> late)", int(fake.sum()))
    return s


def last_stop_spikes(s, c):
    """A last reported delay more than `last_spike_min` above the previous report has nothing after it to confirm it
    (e.g. 9-32 min late all the way, then 1,323 min at the last stop): set it to empty. Big jumps mid-route are kept,
    because the next report confirms or refutes them."""
    v = s[s.delay.notna()]
    g = v.groupby([v.train_no, v.journey_date])
    last = g.tail(1)
    prev = g.delay.shift().loc[last.index]
    spike = last.index[(last.delay - prev) > c["last_spike_min"]]
    note("unconfirmed last-stop spikes set to empty (> 300 min above the previous report)", len(spike))
    s.loc[spike, "delay"] = np.nan
    return s


def event_times(s, params):
    """Step 5: scheduled and event timestamps (UTC seconds); fix or drop runs whose events go backwards."""
    midnight = (pd.to_datetime(s.journey_date) - IST).astype("int64") // 10**9  # IST midnight in UTC seconds
    s["sched_ts"] = midnight + (s.sched_min * 60).round().astype("int64")
    s = s.sort_values(["train_no", "journey_date", "station_no"])
    s = zero_placeholders(s, params["clean"])
    s = last_stop_spikes(s, params["clean"])
    s["event_ts"] = s.sched_ts + s.delay * 60
    # an event earlier than ANY earlier reported event in the run breaks the order
    latest = s.groupby(["train_no", "journey_date"]).event_ts.transform(lambda e: e.ffill().cummax().shift())
    broken = s.event_ts < latest
    n_broken = broken.groupby([s.train_no, s.journey_date]).transform("sum")
    note("runs with exactly 1 out-of-order stop (that stop set to empty)", int((broken & (n_broken == 1)).sum()))
    s.loc[broken & (n_broken == 1), ["delay", "event_ts"]] = np.nan
    bad_runs = n_broken > 1
    note("runs dropped: more than 1 out-of-order stop", s[bad_runs].groupby(["train_no", "journey_date"]).ngroups)
    return s[~bad_runs]


def stations(s, params):
    """Step 6: coordinates (own code, else renamed old code, else nearest neighbour on the route) and weather cell."""
    feats = json.loads((RAW / "stations.json").read_text(encoding="utf-8"))["features"]
    coords = {f["properties"]["code"]: f["geometry"]["coordinates"] for f in feats if f["geometry"]}
    renames = pd.read_csv(CONFIG / "station_renames.csv", dtype=str)
    old_of = dict(zip(renames.new_code, renames.old_code))
    full = pd.read_csv(RAW / "station_full_names.csv", dtype=str).set_index("station_name").station_full_name
    rows = []
    for code in sorted(s.station_name.unique()):
        src = "own" if code in coords else "renamed" if old_of.get(code) in coords else None
        lon, lat = coords[code if src == "own" else old_of[code]] if src else (np.nan, np.nan)
        rows.append({"station_code": code, "name": full.get(code, code), "lat": lat, "lon": lon, "coord_source": src})
    st = pd.DataFrame(rows)
    missing = st.lat.isna()
    if missing.any():  # nearest station by route distance on any scope train that has coordinates
        stops = s[["train_no", "station_name", "dist_km"]].drop_duplicates().merge(
            st[["station_code", "lat", "lon"]], left_on="station_name", right_on="station_code")
        for i in st.index[missing]:
            code = st.at[i, "station_code"]
            on = stops[stops.train_no.isin(stops.train_no[stops.station_name == code])]
            here = on[on.station_name == code].dist_km.iloc[0]
            near = on[on.lat.notna()].assign(gap=lambda x: (x.dist_km - here).abs()).sort_values("gap").iloc[0]
            st.loc[i, ["lat", "lon", "coord_source"]] = [near.lat, near.lon, f"neighbour:{near.station_name}"]
    note("stations by coordinate source", st.coord_source.str.split(":").str[0].value_counts().to_dict())
    st["cell_id"] = cell_id(st.lat, st.lon, params["weather"]["cell_deg"])
    note("weather cells", st.cell_id.nunique())
    return st


def add_calendar_and_history(s, params):
    """Steps 8-9: holiday window and recent delay at the same stop (journey dates d-10 .. d-4)."""
    f = params["features"]
    hol = pd.to_datetime(pd.read_csv(CONFIG / "holidays.csv").date).to_numpy()
    dates = pd.to_datetime(pd.Series(s.journey_date.unique()))
    near = {d.strftime("%Y-%m-%d"): int(np.abs(hol - d.to_datetime64()).min() <= np.timedelta64(f["holiday_window_days"], "D"))
            for d in dates}
    s["holiday_window"] = s.journey_date.map(near).astype("int8")

    daily = s.pivot_table(index="journey_date", columns=["train_no", "station_no"], values="delay")
    daily.index = pd.to_datetime(daily.index)
    daily = daily.reindex(pd.date_range(daily.index.min(), daily.index.max(), name="jd"))
    span = f["recent_from_days"] - f["recent_to_days"] + 1  # 7 dates: d-10 .. d-4
    recent = daily.rolling(span, min_periods=2).mean().shift(f["recent_to_days"])
    recent = recent.stack(["train_no", "station_no"], future_stack=True).rename("recent_delay").reset_index()
    recent["journey_date"] = recent.pop("jd").dt.strftime("%Y-%m-%d")
    return s.merge(recent, on=["journey_date", "train_no", "station_no"], how="left")


def main():
    params = json.loads((CONFIG / "params.json").read_text())
    print("Step 1: load"); td, sc, d = load(params)
    print("Step 2: schedule"); sc = schedule(sc)
    print("Step 3: align"); d = align(d[d.train_no.isin(set(sc.train_no))], sc)
    print("Steps 4 + scope"); s = clean_and_scope(d, sc, params)
    print("Step 5: event times"); s = event_times(s, params)
    print("Step 6: stations"); st = stations(s, params)
    print("Step 7: weather"); wx = fetch_all(set(st.cell_id), params)
    print("Steps 8-9: holidays, recent history"); s = add_calendar_and_history(s, params)

    s = s.merge(td[["train_no", "type_code"]], on="train_no", how="left")
    s = s.merge(st[["station_code", "cell_id"]], left_on="station_name", right_on="station_code").drop(columns="station_name")
    s["event_hour"] = (s.event_ts // 3600 * 3600).astype("Int64")
    w = wx[["cell_id", "hour_ts", "vis_m", "fog", "fog_severity", "fog_hours_12h", "temp_c", "rh_pct", "wind_kmh", "precip_3h"]]
    s = s.merge(w.rename(columns={"hour_ts": "event_hour"}).astype({"event_hour": "Int64"}), on=["cell_id", "event_hour"], how="left")
    sp = params["split"]
    s["split"] = np.select([s.journey_date <= sp["train"][1], s.journey_date <= sp["val"][1]], ["train", "val"], "test")
    s["is_origin"] = (s.station_no == 1).astype("int8")
    cols = ["train_no", "journey_date", "split", "station_no", "station_code", "is_origin", "dist_km", "sched_min", "arr_min",
            "dep_min", "sched_ts", "delay", "event_ts", "type_code", "holiday_window", "recent_delay", "cell_id",
            "vis_m", "fog", "fog_severity", "fog_hours_12h", "temp_c", "rh_pct", "wind_kmh", "precip_3h"]
    s = s[cols].sort_values(["train_no", "journey_date", "station_no"]).reset_index(drop=True)

    OUT.mkdir(parents=True, exist_ok=True)
    s.to_parquet(OUT / "stops.parquet", index=False)
    st.to_parquet(OUT / "stations.parquet", index=False)
    wx.to_parquet(OUT / "weather_hourly.parquet", index=False)
    valid = s.delay.notna()
    note("stops rows (run x window stop)", len(s))
    note("stops with a valid delay", int(valid.sum()))
    note("valid stops missing weather", int((valid & s.vis_m.isna()).sum()))
    note("runs per split", s.drop_duplicates(["train_no", "journey_date"]).split.value_counts().to_dict())
    note("valid stops in fog (visibility < 1 km) per split", s[valid & (s.fog == 1)].split.value_counts().to_dict())
    write_card()


def write_card():
    card = ROOT / "reports" / "data_card.md"
    text = card.read_text(encoding="utf-8") if card.exists() else "# Data card\n"
    text = text.split("\n## Phase 2")[0].rstrip() + "\n\n## Phase 2: prepare.py\n\n| Step | Count |\n|---|---|\n"
    text += "".join(f"| {k} | {v:,} |\n" if isinstance(v, (int, np.integer)) else f"| {k} | {v} |\n" for k, v in counts.items())
    card.parent.mkdir(exist_ok=True)
    card.write_text(text, encoding="utf-8")
    print(f"Wrote data/processed/*.parquet and {card.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
