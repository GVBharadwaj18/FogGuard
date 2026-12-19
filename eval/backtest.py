"""Phase 6. Backtest: replay real CNB connections through fogmode.risk + fogmode.policy (design.md §7.6).

Picks theta_alert on validation (most missed connections alerted >= 30 min ahead with false alarms <= 15%), writes it
to config/params.json, then runs the test split once. Writes reports/backtest_report.md.
Run: python eval/backtest.py [--journeys N]   (N per split, default 2000; journeys are sampled with a fixed seed)
"""
import argparse
import hashlib
import json
import pathlib
import sys
import time

import lightgbm as lgb
import numpy as np
import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from fogmode.features import build_features  # noqa: E402
from fogmode.model import in_range, load_model, predict_b1, widen  # noqa: E402
from fogmode.policy import apply_policy, new_state  # noqa: E402
from fogmode.quantiles import transfer_minutes  # noqa: E402
from fogmode.risk import assess, cnb_delay, departure_ts  # noqa: E402
from pipeline.build_rows import window_mean_excluding_own  # noqa: E402

P, MODEL, CONFIG = ROOT / "data" / "processed", ROOT / "model", ROOT / "config"
IST_S, TICK = 19800, 300


def sha_u(*parts):
    """Uniform in (0, 1) from a sha256 of the parts: the backtest's synthetic truth (passenger profile, transfer time)."""
    return (int.from_bytes(hashlib.sha256("|".join(map(str, parts)).encode()).digest()[:8], "big") + 0.5) / 2**64


class World:
    """Everything the app would know, built from stops.parquet and weather_hourly.parquet."""

    def __init__(self, params):
        self.params = params
        s = pd.read_parquet(P / "stops.parquet")
        s["run"] = s.groupby(["train_no", "journey_date"], sort=False).ngroup()
        last = pd.read_csv(ROOT / "data" / "raw" / "combined_schedule.csv", dtype={"train_no": str},
                           usecols=["train_no", "station_no"]).groupby("train_no").station_no.max()
        w = params["features"]["load_window_min"] * 60
        load = np.zeros(len(s))
        for _, g in s.groupby("station_code"):
            t = np.sort(g.sched_ts.to_numpy())
            load[g.index] = np.searchsorted(t, g.sched_ts + w, "right") - np.searchsorted(t, g.sched_ts - w, "left") - 1
        s["sched_load"] = load
        self.s = s
        self.trains = {}
        for tr, g in s.drop_duplicates(["train_no", "station_no"]).groupby("train_no"):
            cnb = g[g.station_code == "CNB"].iloc[0]
            self.trains[tr] = {"train_no": tr, "type_code": g.type_code.iloc[0], "last_station_no": int(last[tr]),
                               "hub_sn": int(cnb.station_no), "cnb_arr_min": cnb.arr_min, "cnb_dep_min": cnb.dep_min,
                               "stops": {int(x.station_no): {"dist_km": x.dist_km, "sched_min": x.sched_min, "cell_id": x.cell_id,
                                                             "code": x.station_code} for x in g.itertuples()}}
        self.runs = {}
        for (tr, d), g in s.groupby(["train_no", "journey_date"]):
            v = g[g.delay.notna()]
            self.runs[(tr, d)] = {
                "run": int(g.run.iloc[0]), "train_no": tr, "journey_date": d,
                "midnight_ts": int((pd.Timestamp(d) - pd.Timedelta(seconds=IST_S)).timestamp()),
                "holiday_window": int(g.holiday_window.iloc[0]),
                "all_reports": sorted((int(x.station_no), x.delay, int(x.event_ts)) for x in v.itertuples()),
                "recent_delay": {int(x.station_no): (None if pd.isna(x.recent_delay) else x.recent_delay) for x in g.itertuples()},
                "sched_load": {int(x.station_no): int(x.sched_load) for x in g.itertuples()}}
        v = s[s.delay.notna()]
        self.ev, self.dl, self.rn = v.event_ts.to_numpy(), v.delay.to_numpy(), v.run.to_numpy()
        # plan-B index: each run's scheduled CNB departure and the stations it calls at after CNB
        self.departures = []
        for key, run in self.runs.items():
            t = self.trains[key[0]]
            if np.isnan(t["cnb_dep_min"]):
                continue
            after = {st["code"] for sn, st in t["stops"].items() if sn > t["hub_sn"]}
            self.departures.append((run["midnight_ts"] + round(t["cnb_dep_min"] * 60), key, after))
        self.departures.sort()
        wx = pd.read_parquet(P / "weather_hourly.parquet")
        self.cells = {c: k for k, c in enumerate(sorted(wx.cell_id.unique()))}
        self.h0 = int(wx.hour_ts.min())
        cols = ["vis_m", "fog_hours_12h", "temp_c", "rh_pct", "wind_kmh", "precip_3h"]
        nh = (int(wx.hour_ts.max()) - self.h0) // 3600 + 1
        self.grid = np.full((len(self.cells), nh, len(cols)), np.nan)
        self.grid[wx.cell_id.map(self.cells), (wx.hour_ts - self.h0) // 3600] = wx[cols].to_numpy()
        self.wcols = cols

    def weather(self, cell, hour_ts):
        return dict(zip(self.wcols, self.grid[self.cells[cell], (hour_ts - self.h0) // 3600]))

    def reports(self, run, as_of):
        return {sn: (d, e) for sn, d, e in run["all_reports"] if e <= as_of}

    def network(self, run_ids, as_of):
        return window_mean_excluding_own(self.ev, self.dl, self.rn, np.asarray(run_ids), np.asarray(as_of, dtype=float),
                                         self.params["features"]["network_window_min"] * 60)


def legs(world, run):
    t = world.trains[run["train_no"]]
    m = run["midnight_ts"]
    arr = None if np.isnan(t["cnb_arr_min"]) else m + round(t["cnb_arr_min"] * 60)
    dep = None if np.isnan(t["cnb_dep_min"]) else m + round(t["cnb_dep_min"] * 60)
    return {"train_no": run["train_no"], "sched_arr_ts": arr, "sched_dep_ts": dep}


def journeys(world, dates, n, seed):
    """Real CNB connections (design.md §7.6) with both CNB delays known, sampled to n."""
    rows = []
    for key, run in world.runs.items():
        if key[1] not in dates:
            continue
        t, lg = world.trains[run["train_no"]], legs(world, run)
        cnb = {sn: d for sn, d, _ in run["all_reports"]}.get(t["hub_sn"])
        if cnb is None:
            continue
        nxt = min((sn for sn in t["stops"] if sn > t["hub_sn"]), default=None)
        rows.append({"key": key, "arr": lg["sched_arr_ts"], "dep": lg["sched_dep_ts"], "next": t["stops"][nxt]["code"] if nxt else None,
                     "dest_sn": nxt})
    df = pd.DataFrame(rows)
    a = df[df.arr.notna()].rename(columns=lambda c: c + "1")
    b = df[df.dep.notna() & df.next.notna()].rename(columns=lambda c: c + "2")
    a["k"], b["k"] = 1, 1
    pairs = a.merge(b, on="k")
    slack = (pairs.dep2 - pairs.arr1) / 60
    pol = world.params["policy"]
    pairs = pairs[(slack >= pol["min_slack_min"]) & (slack <= 120) & (pairs.key1.map(lambda k: k[0]) != pairs.key2.map(lambda k: k[0]))
                  & (pairs.next1 != pairs.next2)]
    return pairs.sample(min(n, len(pairs)), random_state=seed).reset_index(drop=True)


def truth(world, j):
    """Real A and D; synthetic passenger profile and transfer time (an assumption, design.md §7.6)."""
    params, jid = world.params, f"{j.key1}|{j.key2}"
    mix = params["risk"]["transfer"]["backtest_profile_mix"]
    u = sha_u(jid, "profile")
    profile = "STANDARD" if u < mix["STANDARD"] else "FAST" if u < mix["STANDARD"] + mix["FAST"] else "STEP_FREE"
    t_true = transfer_minutes(profile, [sha_u(jid, "truth")], params["risk"]["transfer"])[0] * 60
    r1, r2 = world.runs[j.key1], world.runs[j.key2]
    d1 = {sn: d for sn, d, _ in r1["all_reports"]}[world.trains[r1["train_no"]]["hub_sn"]]
    d2 = {sn: d for sn, d, _ in r2["all_reports"]}[world.trains[r2["train_no"]]["hub_sn"]]
    A = legs(world, r1)["sched_arr_ts"] + d1 * 60
    D = departure_ts(legs(world, r2), [d2], params["risk"]["min_dwell_min"])[0]
    return {"jid": jid, "profile": profile, "A": A, "D": D, "T": t_true, "made": A + t_true <= D}


class Predictor:
    """Delay change from stop i to CNB with the shipped model (B1 if out of range), batched for speed."""

    def __init__(self, world):
        self.world, self.m = world, load_model(MODEL)
        meta = self.m["meta"]
        self.lgbm = meta["shipped"].startswith("LGBM")
        if self.lgbm:
            v = meta["lgbm_star"][-2:].lower()
            self.boosters = [lgb.Booster(model_file=str(MODEL / f"lgbm_{v}_{q}.txt")) for q in ("q10", "q50", "q90")]
        self.cache = {}

    def batch(self, queries):
        """queries: list of (run, i, as_of). Fills the cache with (q10, q50, q90)."""
        todo = [q for q in dict.fromkeys(queries) if q not in self.cache]
        if not todo:
            return
        w = self.world
        net = w.network([w.runs[k]["run"] for k, _, _ in todo], [t for _, _, t in todo])
        feats = []
        for (k, i, t), nd in zip(todo, net):
            run, tr = w.runs[k], w.trains[k[0]]
            r = {**run, "reports": w.reports(run, t)}
            feats.append(build_features(tr, r, i, tr["hub_sn"], t, None if np.isnan(nd) else nd, w.weather))
        meta = self.m["meta"]
        if self.lgbm:
            x = pd.DataFrame(feats)[meta["features"]]
            x["type_code"] = pd.Categorical(x.type_code.astype(str), categories=meta["type_code_categories"])
            x = x.astype({c: float for c in meta["features"] if c != "type_code"})
            pr = np.sort(np.column_stack([b.predict(x) for b in self.boosters]), axis=1)
        for n, ((k, i, t), f) in enumerate(zip(todo, feats)):
            ok = self.lgbm and in_range(self.m, {**f, "type_code": str(f["type_code"])})
            tr = w.trains[k[0]]
            self.cache[(k, i, t)] = widen(meta, pr[n]) if ok else predict_b1(self.m, k[0], i, tr["hub_sn"], tr["type_code"], tr["hub_sn"] - i)


def prior(world, train_no):
    return tuple(world.priors.get(train_no, world.priors_type.get(world.trains[train_no]["type_code"], (0.0, 10.0, 60.0))))


def run_split(world, pred, js, thetas):
    """Assess every journey every 5 min (shared across thetas), then apply the policy for each theta."""
    params = world.params
    ticks = []
    for j in js.itertuples():
        r1, r2 = world.runs[j.key1], world.runs[j.key2]
        l1, l2 = legs(world, r1), legs(world, r2)
        # replay stops 2 h after leg 2 really left (the policy has ended by then: CONNECTED, MISSED or EXPIRED)
        end = min(l2["sched_dep_ts"] + params["policy"]["expire_after_h"] * 3600, truth(world, j)["D"] + 2 * 3600)
        times = range(l1["sched_arr_ts"] - 6 * 3600, int(end) + TICK, TICK)
        ticks.append((j, r1, r2, l1, l2, list(times)))
    # batch all model predictions first
    q = []
    for j, r1, r2, l1, l2, times in ticks:
        for run in (r1, r2):
            hub = world.trains[run["train_no"]]["hub_sn"]
            for t in times:
                reps = world.reports(run, t)
                earlier = [sn for sn in reps if sn < hub]
                if earlier and hub not in reps and not any(sn > hub for sn in reps):
                    q.append(((run["train_no"], run["journey_date"]), max(earlier), t))
    for k in range(0, len(q), 200_000):
        pred.batch(q[k:k + 200_000])
    results = {th: [] for th in thetas}
    for j, r1, r2, l1, l2, times in ticks:
        tru = truth(world, j)
        dists = []
        for t in times:
            d = []
            for run in (r1, r2):
                key = (run["train_no"], run["journey_date"])
                d.append(cnb_delay(world.reports(run, t), world.trains[key[0]]["hub_sn"],
                                   lambda i, key=key, t=t: pred.cache[(key, i, t)], prior(world, key[0])))
            dists.append(d)
        assessed = [assess(l1, l2, d1, d2, tru["profile"], t, params) for t, (d1, d2) in zip(times, dists)]
        for th in thetas:
            p = {**params, "policy": {**params["policy"], "theta_alert": th}}
            st, emails, plan_bs = new_state(), [], []
            for t, a, (d1, d2) in zip(times, assessed, dists):
                st, kind = apply_policy(st, a, t, l2["sched_dep_ts"], p)
                if kind:
                    emails.append((kind, t))
                if kind in ("AT_RISK", "MISSED"):
                    plan_bs.append(plan_b_check(world, pred, j, l1, l2, d1, d2, tru, t))
                if st["state"] == "ENDED":
                    break
            p60 = next((a["p_miss"] for t, a in zip(times, assessed) if t >= l1["sched_arr_ts"] - 3600), None)
            results[th].append({**tru, "emails": emails, "end": st["end_reason"], "p60": p60, "plan_b": plan_bs})
    return results


def plan_b_check(world, pred, j, l1, l2, d1, d2, tru, as_of):
    """Plan B exactly as the app picks it at this tick, then: could the passenger really have caught it?
    Returns None (no plan B offered), True/False, or "unknown" (the plan-B train has no CNB report)."""
    params, dest = world.params, j.next2
    lo, hi = l2["sched_dep_ts"], l2["sched_dep_ts"] + params["policy"]["plan_b_window_h"] * 3600
    cands = []
    for dep, key, after in world.departures:
        if dep <= lo or dep > hi or key[0] == l2["train_no"] or dest not in after:
            continue
        run = world.runs[key]
        hub = world.trains[key[0]]["hub_sn"]
        reps = world.reports(run, as_of)
        earlier = [sn for sn in reps if sn < hub]
        if earlier and hub not in reps and not any(sn > hub for sn in reps):
            pred.batch([(key, max(earlier), as_of)])
        dist = cnb_delay(reps, hub, lambda i, key=key: pred.cache[(key, i, as_of)], prior(world, key[0]))
        cands.append(({**legs(world, run), "key": key}, dist))
    pb = assess(l1, l2, d1, d2, tru["profile"], as_of, params, cands)["plan_b"]
    if pb is None:
        return None
    key = next(c[0]["key"] for c in cands if c[0]["train_no"] == pb["train_no"] and c[0]["sched_dep_ts"] == pb["sched_dep_ts"])
    run = world.runs[key]
    d = {sn: dl for sn, dl, _ in run["all_reports"]}.get(world.trains[key[0]]["hub_sn"])
    if d is None:
        return "unknown"
    D = departure_ts(legs(world, run), [d], params["risk"]["min_dwell_min"])[0]
    return bool(tru["A"] + tru["T"] <= D)


def score(res):
    r = pd.DataFrame(res)
    missed, made = r[~r.made], r[r.made]
    first_alert = lambda e: min((t for k, t in e if k in ("AT_RISK", "MISSED")), default=None)
    early = missed.apply(lambda x: (fa := first_alert(x.emails)) is not None and fa <= x.A - 1800, axis=1)
    false = made.emails.map(lambda e: any(k in ("AT_RISK", "MISSED") for k, _ in e))
    cal = r.dropna(subset=["p60"]).assign(b=lambda d: np.minimum((d.p60 * 10).astype(int), 9))
    cg = cal.groupby("b").agg(p=("p60", "mean"), obs=("made", lambda m: 1 - m.mean()), n=("made", "size"))
    return {"journeys": len(r), "missed share": 1 - r.made.mean(),
            "missed alerted >= 30 min before A": early.mean() if len(missed) else float("nan"),
            "false alarms (made but alerted)": false.mean() if len(made) else float("nan"),
            "emails per journey": r.emails.map(len).mean(),
            "plan B offered (share of alert emails)": (lambda x: sum(v is not None for v in x) / max(len(x), 1))(sum(r.plan_b, [])),
            "plan B actually catchable": (lambda x: sum(v is True for v in x) / max(sum(isinstance(v, bool) for v in x), 1))(sum(r.plan_b, [])),
            "calibration error (10 bins, 60 min before)": float((cg.p - cg.obs).abs().mul(cg.n).sum() / cg.n.sum())}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--journeys", type=int, default=2000)
    args = ap.parse_args()
    t0 = time.time()
    params = json.loads((CONFIG / "params.json").read_text())
    world = World(params)
    b1 = load_model(MODEL)["b1"]
    world.priors, world.priors_type = {k: tuple(v) for k, v in b1["cnb_prior"].items()}, {k: tuple(v) for k, v in b1["cnb_prior_type"].items()}
    pred = Predictor(world)
    sp = params["split"]
    dates = lambda name: {d.strftime("%Y-%m-%d") for d in pd.date_range(*sp[name])}
    out = {}
    grid = params["policy"]["theta_alert_grid"]
    for name, thetas in [("val", grid), ("test", None)]:
        js = journeys(world, dates(name), args.journeys, seed=0)
        if name == "test":
            thetas = [chosen]
        print(f"{name}: {len(js)} journeys ({time.time() - t0:.0f} s)")
        res = run_split(world, pred, js, thetas)
        out[name] = {th: score(r) for th, r in res.items()}
        if name == "val":
            ok = {th: s for th, s in out["val"].items() if s["false alarms (made but alerted)"] <= 0.15}
            chosen = max(ok, key=lambda th: ok[th]["missed alerted >= 30 min before A"]) if ok else max(grid)
            params["policy"]["theta_alert"] = chosen
            (CONFIG / "params.json").write_text(json.dumps(params, indent=2) + "\n", encoding="utf-8")
            print(f"theta_alert = {chosen}" + ("" if ok else " (no setting met false alarms <= 15%; strictest used)"))
    write_report(out, chosen, bool(ok))
    print(f"done in {time.time() - t0:.0f} s")


def write_report(out, chosen, rule_met=True):
    md = ["# Backtest report", "", "Written by `eval/backtest.py`: real CNB connections replayed every 5 minutes through "
          "`fogmode.risk` and `fogmode.policy` (design.md §7.6). Arrival and departure times are real; each passenger's "
          "profile and transfer time are synthetic (an assumption, design.md §10 item 6).", "",
          f"**theta_alert = {chosen}**, chosen on validation: most missed connections alerted ≥ 30 min ahead with false alarms ≤ 15%."
          if rule_met else f"**theta_alert = {chosen}.** No setting met false alarms ≤ 15% on validation, so the strictest "
          "setting in the grid was used (the rule's fallback).", ""]
    for name, by_th in out.items():
        cols = list(next(iter(by_th.values())).keys())
        md += [f"## {'Validation (1–18 Jan 2026)' if name == 'val' else 'Test (19 Jan – 7 Feb 2026), run once'}", "",
               "| theta_alert | " + " | ".join(cols) + " |", "|---|" + "---|" * len(cols)]
        md += [f"| {th} | " + " | ".join(f"{v:,.0f}" if c == "journeys" else f"{v:.3f}" for c, v in s.items()) + " |" for th, s in by_th.items()]
        md.append("")
    (ROOT / "reports" / "backtest_report.md").write_text("\n".join(md), encoding="utf-8")


if __name__ == "__main__":
    main()
