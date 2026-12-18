"""Phase 1. Re-run the download-day checks (design.md §2, D1 and D3) on data/raw/ and write reports/data_card.md.

Run: python pipeline/check_raw.py
Exits with code 1 if any check fails, so it can gate the later phases.
"""
import collections
import json
import pathlib
import sys

import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
CONFIG = ROOT / "config"
REPORT = ROOT / "reports" / "data_card.md"

EXPECTED_COLUMNS = {
    "combined_delay.csv": ["date", "station_no", "station_name", "delay", "train_no"],
    "combined_schedule.csv": ["station_no", "station_name", "distance_from_origin", "arrival_day",
                              "arrival_time", "departure_day", "departure_time", "train_no"],
    "train_details.csv": ["train_no", "train_name", "type_code"],
    "station_full_names.csv": ["station_name", "station_full_name", "station_zone", "station_address"],
}
TEXT = {"train_no": str, "station_name": str, "date": str}


def main():
    params = json.loads((CONFIG / "params.json").read_text())
    scope, clean = params["scope"], params["clean"]
    train_end = params["split"]["train"][1]
    checks = []  # (name, passed, detail)
    facts = []   # (name, value)

    def check(name, passed, detail=""):
        checks.append((name, bool(passed), detail))

    # --- files and columns
    missing = [f for f in [*EXPECTED_COLUMNS, "stations.json"] if not (RAW / f).exists()]
    check("All 5 raw files present in data/raw/", not missing, f"missing: {missing}" if missing else "")
    if missing:
        return finish(checks, facts)
    for f, cols in EXPECTED_COLUMNS.items():
        got = list(pd.read_csv(RAW / f, nrows=0).columns)
        check(f"Columns of {f}", got == cols, "" if got == cols else f"got {got}")

    # --- small files
    td = pd.read_csv(RAW / "train_details.csv", dtype=TEXT)
    sc = pd.read_csv(RAW / "combined_schedule.csv", dtype=TEXT)
    sf = pd.read_csv(RAW / "station_full_names.csv", dtype=TEXT)
    unpadded = int((td.train_no.str.len() < 5).sum())
    td["train_no"] = td.train_no.str.zfill(5)  # train_details drops leading zeros; the other files don't
    dup_trains = set(td.train_no[td.train_no.duplicated(keep=False)])
    facts += [("train_details rows", len(td)), ("train_details train_no shorter than 5 digits (padded)", unpadded),
              ("Duplicate train_no in train_details (excluded)", len(dup_trains)),
              ("type_code counts", dict(td.type_code.value_counts())),
              ("Schedule rows / trains", f"{len(sc):,} / {sc.train_no.nunique():,}"),
              ("station_full_names rows", len(sf))]
    check("Every schedule train is in train_details (after padding)", set(sc.train_no) <= set(td.train_no))
    check("Schedule has no duplicate (train_no, station_no)", not sc.duplicated(["train_no", "station_no"]).any())
    times = pd.concat([sc.arrival_time, sc.departure_time]).dropna()
    check("Schedule times are all HH:MM with hour <= 23",
          times.str.fullmatch(r"([01]\d|2[0-3]):[0-5]\d").all())
    hub_trains = set(sc.train_no[sc.station_name == scope["hub"]])
    check(f"Hub {scope['hub']} exists in the schedule", hub_trains, f"{len(hub_trains)} trains stop there")

    # --- delay file, in chunks (38 M rows)
    multiday = set(sc.train_no[sc.arrival_day.fillna("1") != "1"])
    sched_name = sc.set_index(["train_no", "station_no"]).station_name
    n = empty = out_of_range = early = dup = joined = mismatched = 0
    dmin, dmax = "9999", "0000"
    lens = collections.Counter()
    groups, groups_with_origin = collections.Counter(), collections.Counter()
    train_dates = collections.defaultdict(set)
    for ch in pd.read_csv(RAW / "combined_delay.csv", dtype={**TEXT, "station_no": str}, chunksize=4_000_000):
        n += len(ch)
        empty += int(ch.delay.isna().sum())
        v = ch.delay.dropna()
        out_of_range += int(((v < clean["delay_min"]) | (v > clean["delay_max"])).sum())
        early += int((v < 0).sum())
        dmin, dmax = min(dmin, ch.date.min()), max(dmax, ch.date.max())
        lens.update(ch.train_no.str.len())
        dup += int(ch.duplicated(["date", "train_no", "station_no"]).sum())
        names = sched_name.reindex(pd.MultiIndex.from_arrays([ch.train_no, ch.station_no])).to_numpy()
        found = pd.notna(names)
        joined += int(found.sum())
        mismatched += int((found & (names != ch.station_name.to_numpy())).sum())
        md = ch[ch.train_no.isin(multiday)]
        has_origin = md.groupby(["train_no", "date"]).station_no.agg(lambda s: (s == "1").any())
        for (t, _), ok in has_origin.items():
            groups[t] += 1
            groups_with_origin[t] += bool(ok)
        hv = ch[ch.train_no.isin(hub_trains) & ch.delay.notna() & (ch.date <= train_end)]
        for t, d in zip(hv.train_no, hv.date):
            train_dates[t].add(d)
    # A train that doesn't run daily but always has station 1 in each (train, date) group dates runs by their start.
    nondaily = [t for t in groups if groups[t] < 120]
    g_all = sum(groups[t] for t in nondaily)
    g_origin = sum(groups_with_origin[t] for t in nondaily)
    facts += [("Delay rows", f"{n:,}"), ("Empty delay", f"{empty:,} ({empty / n:.2%})"),
              (f"Delay outside [{clean['delay_min']}, {clean['delay_max']}] (set to empty in Phase 2)", f"{out_of_range:,}"),
              ("Early arrivals (negative delay, kept)", f"{early:,}"),
              ("Delay rows whose station_name differs from the schedule at the same station_no",
               f"{mismatched:,} of {joined:,} ({mismatched / max(joined, 1):.2%})"),
              ("Non-daily multi-day trains used for the date check", f"{len(nondaily):,} trains, {g_all:,} runs")]
    check("Delay file train_no is always 5 digits", set(lens) == {5}, str(dict(lens)))
    check("Delay dates cover 2025-02-08 .. 2026-02-07", (dmin, dmax) == ("2025-02-08", "2026-02-07"), f"{dmin} .. {dmax}")
    check("No duplicate (date, train_no, station_no)", dup == 0, f"{dup:,} duplicates")
    check("`date` is the journey start date", g_all and g_origin / g_all >= 0.99,
          f"{g_origin / max(g_all, 1):.2%} of non-daily multi-day runs include station 1")

    # --- scope preview and coordinates (design.md §3, D3)
    first_ok = {t for t in hub_trains if t[0] in scope["train_no_first_digits"] and t not in dup_trains}
    in_scope = sorted(t for t in first_ok if len(train_dates[t]) >= scope["min_train_dates"])
    s = sc[sc.train_no.isin(in_scope)].assign(dist=lambda x: x.distance_from_origin.astype(float))
    hub_dist = s[s.station_name == scope["hub"]].set_index("train_no").dist
    s = s[(s.dist - s.train_no.map(hub_dist)).abs() <= scope["window_km"]]
    stations = set(s.station_name)
    features = json.loads((RAW / "stations.json").read_text(encoding="utf-8"))["features"]
    with_coords = {f["properties"]["code"] for f in features if f["geometry"]}
    renames = pd.read_csv(CONFIG / "station_renames.csv", dtype=str)
    old_of = dict(zip(renames.new_code, renames.old_code))
    no_coords = sorted(c for c in stations if old_of.get(c, c) not in with_coords)
    facts += [("Scope trains (preview; Phase 2 recomputes)", len(in_scope)),
              ("Scope stations / train-stops in the window", f"{len(stations)} / {len(s):,}"),
              ("stations.json stations / with coordinates", f"{len(features):,} / {len(with_coords):,}")]
    check("Every station_renames old_code has coordinates", renames.old_code.isin(with_coords).all())
    check("Every in-scope station has coordinates (after renames)", not no_coords, f"missing: {no_coords}" if no_coords else "")

    # --- holidays (design.md D4)
    hol = pd.read_csv(CONFIG / "holidays.csv", parse_dates=["date"])
    per_year = hol.date.dt.year.value_counts().to_dict()
    check("holidays.csv has 17 gazetted holidays for 2025 and for 2026", per_year == {2025: 17, 2026: 17}, str(per_year))

    return finish(checks, facts)


def finish(checks, facts):
    failed = [c for c in checks if not c[1]]
    lines = ["# Data card", "", "Written by `pipeline/check_raw.py` from `data/raw/`. Sources, licences and rules: design.md §2.", "",
             f"**Checks: {len(checks) - len(failed)} of {len(checks)} passed.**", "",
             "| Check | Result | Detail |", "|---|---|---|"]
    lines += [f"| {name} | {'PASS' if ok else '**FAIL**'} | {detail} |" for name, ok, detail in checks]
    lines += ["", "## Facts", "", "| Fact | Value |", "|---|---|"]
    lines += [f"| {name} | {value} |" for name, value in facts]
    REPORT.parent.mkdir(exist_ok=True)
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    for name, ok, detail in checks:
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" ({detail})" if detail else ""))
    print(f"\nWrote {REPORT.relative_to(ROOT)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
