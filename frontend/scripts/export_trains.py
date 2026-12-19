"""Writes frontend/public/trains.json for the register form: scope trains, CNB times, stops after CNB, run dates.
Codes, names and timetable only: no delay data (the dataset has no licence). Run from the repo root."""
import json, pathlib, sys
import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from eval.backtest import World  # noqa: E402

params = json.loads((ROOT / "config" / "params.json").read_text())
world = World(params)
first, last = params["split"]["test"]
lead_in = (pd.Timestamp(first) - pd.Timedelta(days=3)).date().isoformat()  # leg 2 may have started up to 2 days earlier
stations = pd.read_parquet(ROOT / "data" / "processed" / "stations.parquet").set_index("station_code").name.to_dict()
td = pd.read_csv(ROOT / "data" / "raw" / "train_details.csv", dtype={"train_no": str}, usecols=["train_no", "train_name"])
names = td.assign(train_no=td.train_no.str.zfill(5)).drop_duplicates("train_no").set_index("train_no").train_name.to_dict()
num = lambda v: None if pd.isna(v) else float(v)
trains = [{"train_no": tr, "name": names.get(tr) or tr, "type_code": t["type_code"],
           "cnb_arr_min": num(t["cnb_arr_min"]), "cnb_dep_min": num(t["cnb_dep_min"]),
           "after_cnb": [{"code": s["code"], "name": stations.get(s["code"], s["code"])}
                         for sn, s in sorted(t["stops"].items()) if sn > t["hub_sn"]],
           "run_dates": sorted(d for (x, d) in world.runs if x == tr and lead_in <= d <= last)}
          for tr, t in sorted(world.trains.items())]
out = {"replay": {"first": first, "last": last}, "theta_alert": params["policy"]["theta_alert"],
       "min_slack_min": params["policy"]["min_slack_min"], "max_slack_min": params["policy"]["plan_b_window_h"] * 60,
       "trains": trains}
assert len(trains) == 92 and all(t["run_dates"] for t in trains)
(ROOT / "frontend" / "public" / "trains.json").write_text(json.dumps(out, separators=(",", ":")))
print(f"{len(trains)} trains written")
