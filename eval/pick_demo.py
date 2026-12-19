"""Phase 8. Pick the demo scenarios from the test period (design.md §9, Phase 8): the first journey, by date, of each kind
    S1 connected with no email;
    S2 AT_RISK then RECOVERED, and the connection was really made;
    S3 AT_RISK then MISSED, the connection was really missed, the plan B offered was really catchable, and there was fog
       on leg 1's route when the AT_RISK email went out (this is Fog Mode's showcase).
Uses the backtest's own replay (eval/backtest.py), so the expected emails are what the app's code decides.
Writes build/demo_scenarios.json for scripts/replay_fast.py. Run: python eval/pick_demo.py
"""
import datetime as dt
import json
import pathlib
import sys

import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from eval.backtest import CONFIG, MODEL, Predictor, World, journeys, legs, run_split  # noqa: E402
from fogmode.model import load_model  # noqa: E402

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
OUT = ROOT / "build" / "demo_scenarios.json"
KINDS = {
    "S1": lambda r: not r["emails"] and r["end"] == "CONNECTED" and r["made"],
    "S2": lambda r: [k for k, _ in r["emails"]] == ["AT_RISK", "RECOVERED"] and r["end"] == "CONNECTED" and r["made"],
    "S3": lambda r: [k for k, _ in r["emails"]] == ["AT_RISK", "MISSED"] and not r["made"] and True in r["plan_b"],
}


def foggy(world, key1, t, fog_m):
    """Fog (visibility < fog_m) on leg 1's remaining route to CNB at time t: the check behind the email's weather line."""
    tr, hour = world.trains[key1[0]], int(t) // 3600 * 3600
    done = [sn for sn, (_, e) in world.reports(world.runs[key1], t).items() if sn <= tr["hub_sn"]]
    ahead = [sn for sn in tr["stops"] if (max(done) if done else 0) < sn <= tr["hub_sn"]] or [tr["hub_sn"]]
    return any(world.weather(tr["stops"][sn]["cell_id"], hour)["vis_m"] < fog_m for sn in ahead)


def iso(ts):
    return dt.datetime.fromtimestamp(ts, IST).isoformat()


def main():
    params = json.loads((CONFIG / "params.json").read_text())
    world = World(params)
    b1 = load_model(MODEL)["b1"]
    world.priors = {k: tuple(v) for k, v in b1["cnb_prior"].items()}
    world.priors_type = {k: tuple(v) for k, v in b1["cnb_prior_type"].items()}
    pred = Predictor(world)
    theta = params["policy"]["theta_alert"]
    dates = {d.strftime("%Y-%m-%d") for d in pd.date_range(*params["split"]["test"])}
    js = journeys(world, dates, 10**9, seed=0).sort_values(["arr1", "dep2"]).reset_index(drop=True)
    found = {}
    for start in range(0, len(js), 200):  # in date order, until every kind is found
        chunk = js.iloc[start:start + 200].reset_index(drop=True)
        for j, r in zip(chunk.itertuples(), run_split(world, pred, chunk, [theta])[theta]):
            name = next((n for n, ok in KINDS.items() if n not in found and ok(r)), None)
            if name == "S3" and not foggy(world, j.key1, r["emails"][0][1], params["weather"]["fog_vis_m"]):
                name = None
            if not name:
                continue
            l1 = legs(world, world.runs[j.key1])
            found[name] = {
                "leg1_train_no": j.key1[0], "journey_date": j.key1[1], "leg2_train_no": j.key2[0], "leg2_journey_date": j.key2[1],
                "destination_code": j.next2, "transfer_profile": r["profile"],
                "start": iso(l1["sched_arr_ts"] - 6 * 3600),  # the backtest's first tick
                "expected_emails": [k for k, _ in r["emails"]], "expected_end": r["end"],
                "leg1_arrives": iso(r["A"]), "leg2_departs": iso(r["D"]), "transfer_min": round(r["T"] / 60, 1)}
            print(f"{name}: {found[name]}")
        print(f"  searched {min(start + 200, len(js)):,} of {len(js):,} connections", flush=True)
        if len(found) == len(KINDS):
            break
    missing = sorted(set(KINDS) - set(found))
    assert not missing, f"no journey of kind {missing} in the test period"
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps({k: found[k] for k in sorted(found)}, indent=2), encoding="utf-8")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
