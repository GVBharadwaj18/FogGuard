"""Phase 7. Load TRAIN, RUN and WEATHER items into DynamoDB and set the first CLOCK. design.md §7.4.

Runs: every scope run with a journey date from 3 days before the test period to its end (trains already running on
19 Jan need their RUN item). Reports start empty; IngestFn fills them from the replay files.
Run after `sam deploy`: python scripts/load_tables.py [--table fogmode]
"""
import argparse
import json
import pathlib
import sys

import boto3
import numpy as np
import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from eval.backtest import World  # noqa: E402
from fogmode import store  # noqa: E402

WX_COLS = ["vis_m", "fog_hours_12h", "temp_c", "rh_pct", "wind_kmh", "precip_3h"]


def replay_window(params):
    """(first journey date, first clock ts, last ts) of the replay: the test period plus 3 lead-in days."""
    start, end = (pd.Timestamp(d) for d in params["split"]["test"])
    ist = pd.Timedelta(hours=5, minutes=30)
    return start - pd.Timedelta(days=3), int((start - ist).timestamp()), int((end + pd.Timedelta(days=1) - ist).timestamp())


def items(world, params):
    """Yield every item to load (plain Python; converted with store.to_item when written)."""
    first_date, clock_ts, end_ts = replay_window(params)
    names = pd.read_parquet(ROOT / "data" / "processed" / "stations.parquet").set_index("station_code").name.to_dict()
    td = pd.read_csv(ROOT / "data" / "raw" / "train_details.csv", dtype={"train_no": str}, usecols=["train_no", "train_name"])
    train_names = td.assign(train_no=td.train_no.str.zfill(5)).drop_duplicates("train_no").set_index("train_no").train_name.to_dict()
    nan = lambda v: None if v is None or (isinstance(v, float) and np.isnan(v)) else v
    for tr, t in world.trains.items():
        prior = world.priors.get(tr, world.priors_type.get(t["type_code"], (0.0, 10.0, 60.0)))
        yield {**store.train_key(tr), "train_no": tr, "name": train_names.get(tr), "type_code": t["type_code"], "last_station_no": t["last_station_no"],
               "hub_sn": t["hub_sn"], "cnb_arr_min": nan(t["cnb_arr_min"]), "cnb_dep_min": nan(t["cnb_dep_min"]),
               "prior": list(prior),
               "stops": {sn: {**s, "name": names.get(s["code"], s["code"])} for sn, s in t["stops"].items()}}
    for (tr, d), r in world.runs.items():
        if pd.Timestamp(d) < first_date or d > params["split"]["test"][1]:
            continue
        yield {**store.run_key(tr, d), "train_no": tr, "journey_date": d, "midnight_ts": r["midnight_ts"],
               "holiday_window": r["holiday_window"], "recent_delay": r["recent_delay"], "sched_load": r["sched_load"],
               "reports": {}}
    cells = sorted(world.cells, key=world.cells.get)
    # whole UTC hours, as in the data and as EvaluateFn looks them up (the clock starts at IST midnight = :30 UTC)
    for h in range((clock_ts - 4 * 86400) // 3600 * 3600, end_ts + 3600, 3600):  # lead-in runs can start 3 days earlier
        assert h % 3600 == 0 and (h - world.h0) % 3600 == 0
        k = (h - world.h0) // 3600
        if 0 <= k < world.grid.shape[1]:
            yield {**store.weather_key(h), "cells": {c: [nan(float(v)) for v in world.grid[i, k]] for i, c in enumerate(cells)}}
    yield {**store.CLOCK, "as_of_ts": clock_ts, "version": 0, "last_tick_id": None}
    yield {**store.NETWORK, "events": []}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--table", default="fogmode")
    args = ap.parse_args()
    params = json.loads((ROOT / "config" / "params.json").read_text())
    world = World(params)
    b1 = json.loads((ROOT / "model" / "b1.json").read_text())
    world.priors, world.priors_type = b1["cnb_prior"], b1["cnb_prior_type"]
    n = 0
    with boto3.resource("dynamodb").Table(args.table).batch_writer() as bw:
        for it in items(world, params):
            bw.put_item(Item=store.to_item(it))
            n += 1
    print(f"loaded {n:,} items into {args.table}")


if __name__ == "__main__":
    main()
