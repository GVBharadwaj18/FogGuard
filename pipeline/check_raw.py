"""Phase 1. Re-run the download-day checks (design.md §2, D1) on data/raw/ and write reports/data_card.md.

Also converts combined_delay.csv (1 GB) to data/interim/delay.parquet once, streaming, so later steps
never hold the CSV in memory.

Run: python pipeline/check_raw.py
"""
import json
import sys
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
INTERIM = ROOT / "data" / "interim"
REPORTS = ROOT / "reports"

EXPECTED_COLUMNS = {
    "combined_delay.csv": ["date", "station_no", "station_name", "delay", "train_no"],
    "combined_schedule.csv": ["station_no", "station_name", "distance_from_origin", "arrival_day",
                              "arrival_time", "departure_day", "departure_time", "train_no"],
    "train_details.csv": ["train_no", "train_name", "type_code"],
    "station_full_names.csv": ["station_name", "station_full_name", "station_zone", "station_address"],
}
TEXT = pa.string()


def delay_parquet() -> Path:
    """Stream combined_delay.csv into a parquet file (built once; delete it to rebuild)."""
    out = INTERIM / "delay.parquet"
    if out.exists():
        return out
    INTERIM.mkdir(parents=True, exist_ok=True)
    types = {"date": pa.date32(), "station_no": pa.int16(), "station_name": TEXT, "delay": pa.float32(), "train_no": TEXT}
    reader = pacsv.open_csv(RAW / "combined_delay.csv", convert_options=pacsv.ConvertOptions(column_types=types),
                            read_options=pacsv.ReadOptions(block_size=64 << 20))
    tmp = out.with_suffix(".tmp")
    with pq.ParquetWriter(tmp, reader.schema, compression="zstd") as w:
        for batch in reader:
            w.write_batch(batch)
    tmp.replace(out)  # only a complete file gets the real name
    return out


def read_small(name: str) -> pd.DataFrame:
    return pd.read_csv(RAW / name, dtype=str, keep_default_na=False, na_values=[""])


def main() -> int:
    missing = [n for n in EXPECTED_COLUMNS if not (RAW / n).exists()]
    if missing:
        print(f"Missing in data/raw/: {missing}. See README 'Data'.")
        return 1
    res, fails = {}, []

    def check(name, ok, value):
        res[name] = value
        if not ok:
            fails.append(name)

    for name, cols in EXPECTED_COLUMNS.items():
        got = list(pd.read_csv(RAW / name, nrows=0).columns)
        check(f"columns {name}", got == cols, got)

    sched = read_small("combined_schedule.csv")
    details = read_small("train_details.csv")
    names = read_small("station_full_names.csv")
    path = delay_parquet()
    t = pq.read_table(path, columns=["date", "station_no", "delay", "train_no"])

    n = t.num_rows
    dmin, dmax = (s.as_py() for s in pc.min_max(t["date"]).values())
    delay = t["delay"]
    n_null = delay.null_count
    out_range = pc.sum(pc.or_(pc.less(delay, -120), pc.greater(delay, 1440))).as_py()
    early = pc.sum(pc.less(delay, 0)).as_py()
    tn_len = pc.unique(pc.utf8_length(t["train_no"])).to_pylist()
    res.update({
        "delay rows": n, "date range": f"{dmin} .. {dmax}",
        "empty delay": f"{n_null} ({n_null / n:.2%})",
        "delay outside [-120, 1440]": f"{out_range} ({out_range / n:.2%}); max {pc.max(delay).as_py():.0f}",
        "early arrivals (delay < 0)": early,
        "station_no range": f"{pc.min(t['station_no']).as_py()} .. {pc.max(t['station_no']).as_py()}",
    })
    check("train_no lengths in combined_delay", tn_len == [5], tn_len)

    days = pd.date_range(dmin, dmax).date
    present = set(pc.unique(t["date"]).to_pylist())
    check("days with no data", len(set(days) - present) == 0, len(set(days) - present))

    keys = pa.table({"d": t["date"], "s": t["station_no"], "t": t["train_no"]})
    n_dup = n - keys.group_by(["d", "s", "t"]).aggregate([]).num_rows
    check("duplicate (date, train, station_no)", True, n_dup)  # prepare.py keeps the first; reported only

    # `date` is the journey start date: every (train, date) group of a multi-day train includes station_no 1
    multi = set(sched.loc[sched["arrival_day"].fillna("1").astype(int) > 1, "train_no"])
    g = keys.group_by(["t", "d"]).aggregate([("s", "min")]).to_pandas()
    gm = g[g["t"].isin(multi)]
    share = float((gm["s_min"] == 1).mean())
    check("multi-day (train, date) groups that include station_no 1", share > 0.99, f"{share:.2%} of {len(gm)}")
    del keys, g, gm

    res["schedule rows / trains"] = f"{len(sched)} / {sched['train_no'].nunique()}"
    dup_stops = sched.duplicated(["train_no", "station_no"]).sum()
    bad_time = 0
    for col in ("arrival_time", "departure_time"):
        v = sched[col].dropna()
        bad_time += int((~v.str.fullmatch(r"([01]\d|2[0-3]):[0-5]\d")).sum())
    check("schedule duplicate stops", dup_stops == 0, int(dup_stops))
    check("schedule bad time formats", bad_time == 0, bad_time)

    lens = details["train_no"].str.len().value_counts().to_dict()
    padded = details["train_no"].str.zfill(5)
    dup_tn = padded[padded.duplicated(keep=False)]
    res["train_details train_no lengths"] = lens
    res["train_details duplicate train_no"] = f"{dup_tn.nunique()} numbers ({len(dup_tn)} rows)"
    unmatched = set(sched["train_no"]) - set(padded)
    check("schedule trains missing from train_details after padding", not unmatched, len(unmatched))
    res["type_code counts"] = details["type_code"].value_counts().to_dict()
    res["station names rows"] = len(names)

    cnb = sched.loc[sched["station_name"] == "CNB", "train_no"].nunique()
    check("trains stopping at CNB", cnb > 0, cnb)
    renamed = pd.read_csv(ROOT / "config" / "station_renames.csv", dtype=str)
    in_sched = set(sched["station_name"])
    check("renames: new codes in schedule", set(renamed["new_code"]) <= in_sched,
          sorted(set(renamed["new_code"]) - in_sched) or "all present")

    write_card(res, fails)
    print(json.dumps(res, indent=1, default=str))
    print("FAILED: " + ", ".join(fails) if fails else "All checks passed.")
    return 1 if fails else 0


def write_card(res: dict, fails: list) -> None:
    REPORTS.mkdir(exist_ok=True)
    lines = ["# Data card", "", "## Raw checks (pipeline/check_raw.py)", "",
             "Source: Kaggle 'Indian Railways - Delay Dataset' (RXYDENXD), scraped from etrain.info. No licence stated: "
             "academic use only, never committed.", "", "| Check | Result |", "|---|---|"]
    for k, v in res.items():
        flag = " **FAIL**" if k in fails else ""
        lines.append(f"| {k} | {v}{flag} |")
    card = REPORTS / "data_card.md"
    rest = ""
    if card.exists():  # keep the sections prepare.py writes
        old = card.read_text(encoding="utf-8")
        i = old.find("\n## Preparation")
        rest = old[i:] if i >= 0 else ""
    card.write_text("\n".join(lines) + "\n" + rest, encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
