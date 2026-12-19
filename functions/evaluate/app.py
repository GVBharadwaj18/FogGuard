"""EvaluateFn: for each active journey, predict -> p_miss -> policy -> conditional write (+ NOTIFY item). design.md §7.5.

Triggered by the TickIngested event {"detail": {"as_of_ts": ...}}. Same core code as eval/backtest.py.
"""
import datetime as dt
import json
import math
import os
import pathlib
import traceback

import boto3
from boto3.dynamodb.conditions import Attr, Key

from fogmode import store
from fogmode.features import build_features
from fogmode.model import load_model, predict_b1, predict_quantiles
from fogmode.policy import apply_policy
from fogmode.risk import assess, cnb_delay

ROOT = pathlib.Path(__file__).resolve().parents[2]
PARAMS = json.loads((ROOT / "config" / "params.json").read_text())
MODEL = load_model(ROOT / "model")
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
WX_COLS = ["vis_m", "fog_hours_12h", "temp_c", "rh_pct", "wind_kmh", "precip_3h"]
HISTORY = 72  # ticks of p_miss kept on the journey (6 h at 5 min), contract C3
POLICY_KEYS = ["state", "risk_streak", "clear_streak", "missed_streak", "last_notified_ts", "end_reason"]
_trains = {}  # SCHED items, loaded once per container


def int_keys(d):
    return {int(k): v for k, v in d.items()}


def load_trains(table):
    if not _trains:
        kw = {"FilterExpression": Attr("sk").eq("SCHED")}
        while True:
            page = table.scan(**kw)
            for it in page["Items"]:
                t = store.from_item(it)
                t["stops"] = int_keys(t["stops"])
                _trains[t["train_no"]] = t
            if "LastEvaluatedKey" not in page:
                break
            kw["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    return _trains


class Tick:
    """Everything read during one tick, cached: RUN states, weather, recent network reports."""

    def __init__(self, table, as_of):
        self.table, self.as_of, self.runs, self.wx = table, as_of, {}, {}
        self.trains = load_trains(table)
        self.net = store.from_item(table.get_item(Key=store.NETWORK).get("Item", {"events": []}))["events"]

    def run(self, train_no, date):
        if (train_no, date) not in self.runs:
            it = self.table.get_item(Key=store.run_key(train_no, date)).get("Item")
            r = store.from_item(it) if it else None
            if r:
                r["reports"] = {int(k): tuple(v) for k, v in r["reports"].items()}
                r["recent_delay"], r["sched_load"] = int_keys(r["recent_delay"]), int_keys(r["sched_load"])
            self.runs[(train_no, date)] = r
        return self.runs[(train_no, date)]

    def weather(self, cell, hour_ts):
        if hour_ts not in self.wx:
            it = self.table.get_item(Key=store.weather_key(hour_ts)).get("Item")
            self.wx[hour_ts] = store.from_item(it)["cells"] if it else {}
        vals = self.wx[hour_ts].get(cell) or [None] * len(WX_COLS)
        return {c: math.nan if v is None else v for c, v in zip(WX_COLS, vals)}

    def network(self, run_id):
        v = [d for ts, d, r, _ in self.net if self.as_of - 3600 < ts <= self.as_of and r != run_id]
        return sum(v) / len(v) if v else None

    def dist(self, train_no, date):
        """Delay distribution at CNB for this run at as_of (design.md §7.1 cases 1-4)."""
        t, run, as_of = self.trains[train_no], self.run(train_no, date), self.as_of
        reps = {sn: rv for sn, rv in run["reports"].items() if rv[1] <= as_of}
        hub = t["hub_sn"]

        def predict(i):
            q = None
            if MODEL["meta"]["shipped"].startswith("LGBM"):
                f = build_features(t, {**run, "reports": reps}, i, hub, as_of, self.network(f"{train_no}#{date}"), self.weather)
                q = predict_quantiles(MODEL, f)
            return q or predict_b1(MODEL, train_no, i, hub, t["type_code"], hub - i)
        return cnb_delay(reps, hub, predict, t["prior"])

    def leg(self, train_no, date):
        t, m = self.trains[train_no], self.run(train_no, date)["midnight_ts"]
        ts = lambda v: None if v is None else m + round(v * 60)
        return {"train_no": train_no, "sched_arr_ts": ts(t["cnb_arr_min"]), "sched_dep_ts": ts(t["cnb_dep_min"])}

    def candidates(self, leg2, dest):
        """Plan-B trains: scope runs that run that date, stop at CNB then at dest, leave CNB within 6 h after leg 2."""
        lo = leg2["sched_dep_ts"]
        hi = lo + PARAMS["policy"]["plan_b_window_h"] * 3600
        out = []
        for tr, t in self.trains.items():
            if tr == leg2["train_no"] or t["cnb_dep_min"] is None or dest not in {s["code"] for sn, s in t["stops"].items() if sn > t["hub_sn"]}:
                continue
            for back in range(0, 3):  # the run that leaves CNB in the window started 0-2 days earlier
                day = dt.datetime.fromtimestamp(lo, IST).date() - dt.timedelta(days=back)
                dep = int(dt.datetime.combine(day, dt.time(), IST).timestamp()) + round(t["cnb_dep_min"] * 60)
                if lo < dep <= hi and self.run(tr, day.isoformat()):
                    out.append((self.leg(tr, day.isoformat()), self.dist(tr, day.isoformat())))
        return out


def hhmm(ts):
    return dt.datetime.fromtimestamp(ts, IST).strftime("%H:%M")


def weather_lines(tick, t1, run1):
    """Visibility at CNB and the lowest on leg 1's remaining route at the current hour (design.md §7.5)."""
    hour = tick.as_of // 3600 * 3600
    stops, hub = t1["stops"], t1["hub_sn"]
    done = [sn for sn, rv in run1["reports"].items() if rv[1] <= tick.as_of and sn <= hub]
    ahead = [sn for sn in stops if (max(done) if done else 0) < sn <= hub] or [hub]
    vis = {sn: tick.weather(stops[sn]["cell_id"], hour)["vis_m"] for sn in ahead}
    vis = {sn: v for sn, v in vis.items() if not math.isnan(v)}
    if not vis:
        return ["Weather: no visibility data for this hour."]
    low = min(vis, key=vis.get)
    cnb = vis.get(hub, tick.weather(stops[hub]["cell_id"], hour)["vis_m"])
    if vis[low] < PARAMS["weather"]["severity_bounds_m"][1]:
        return [f"Dense fog on its route: visibility {vis[low]:.0f} m near {stops[low]['name'].title()} (Kanpur Central {cnb:.0f} m)."]
    if vis[low] < PARAMS["weather"]["fog_vis_m"]:
        return [f"Fog on its route: visibility {vis[low]:.0f} m near {stops[low]['name'].title()}."]
    return ["Weather: clear on its route (no fog)."]


# SNS email is plain text with an ASCII subject: a coloured dot in the body shows severity, the subject gets a tag
BADGE = {"AT_RISK": ("\U0001F7E0", "CONNECTION AT RISK"), "RECOVERED": ("\U0001F7E2", "CONNECTION SAFE AGAIN"),
         "MISSED": ("\U0001F534", "MISSED CONNECTION")}


def message(kind, j, tick, a, plan_b, alts=()):
    t1 = tick.trains[j["leg1"]["train_no"]]
    run1 = tick.run(j["leg1"]["train_no"], j["leg1"]["journey_date"])
    q, t2 = a["leg1_delay_q"], j["leg2"]["train_no"]
    dep = hhmm(tick.leg(t2, j["leg2"]["journey_date"])["sched_dep_ts"])
    dot, title = BADGE[kind]
    head = {"AT_RISK": f"Your {dep} change to train {t2} at Kanpur Central is at risk.",
            "RECOVERED": f"Your {dep} change to train {t2} at Kanpur Central looks safe again.",
            "MISSED": f"You will most likely miss train {t2} ({dep}) at Kanpur Central."}[kind]
    wx = weather_lines(tick, t1, run1)[0]
    lines = [f"{dot} {title}", head, "",
             f"Chance of missing it: {a['p_miss']:.0%}",
             f"Train {j['leg1']['train_no']}: ~{q[1]:.0f} min late at Kanpur Central (likely {q[0]:.0f}\u2013{q[2]:.0f} min)",
             wx]
    if kind != "RECOVERED":
        lines.append(f"Plan B: train {plan_b['train_no']} departs {hhmm(plan_b['sched_dep_ts'])}, {plan_b['p_make']:.0%} catchable"
                     if plan_b else "Plan B: no reliable later train within 6 hours")
        if len(alts) > 1:
            lines.append("Also: " + "; ".join(f"train {x['train_no']} at {hhmm(x['sched_dep_ts'])} ({x['p_make']:.0%})" for x in alts[1:]))
    lines += ["", f"Replay time: {dt.datetime.fromtimestamp(tick.as_of, IST):%d %b %H:%M} IST"]
    subject = {"AT_RISK": f"[AT RISK] Fog Mode: {a['p_miss']:.0%} chance to miss train {t2} at Kanpur Central",
               "RECOVERED": f"[SAFE AGAIN] Fog Mode: train {t2} at Kanpur Central",
               "MISSED": f"[MISSED] Fog Mode: you will likely miss train {t2} at Kanpur Central"}[kind]
    assert subject.isascii(), subject  # SNS refuses a non-ASCII subject
    return subject, "\n".join(lines)


def evaluate(tick, j):
    """New journey item and the notification item (or None) for this tick."""
    l1, l2 = (tick.leg(j[k]["train_no"], j[k]["journey_date"]) for k in ("leg1", "leg2"))
    d1, d2 = (tick.dist(j[k]["train_no"], j[k]["journey_date"]) for k in ("leg1", "leg2"))
    a = assess(l1, l2, d1, d2, j["profile"], tick.as_of, PARAMS)
    st, kind = apply_policy({k: j[k] for k in POLICY_KEYS}, a, tick.as_of, l2["sched_dep_ts"], PARAMS)
    plan_b, alts = j.get("plan_b"), j.get("alternatives") or []
    if kind in ("AT_RISK", "MISSED"):  # plan B only when emailing, as in the backtest
        b = assess(l1, l2, d1, d2, j["profile"], tick.as_of, PARAMS, tick.candidates(l2, j["dest"]))
        plan_b, alts = b["plan_b"], b["alternatives"]
    q = lambda d: list(d[1:]) if d[0] == "q" else [d[1]] * 3
    history = (j.get("p_miss_history") or [])[-(HISTORY - 1):] + [[tick.as_of, a["p_miss"]]]  # for the status page
    new = {**j, **st, "last_p_miss": a["p_miss"], "plan_b": plan_b, "alternatives": alts, "last_eval_ts": tick.as_of, "version": j["version"] + 1,
           "leg1_q": q(d1), "leg2_q": q(d2), "leg1_reported": d1[0] == "fixed", "leg2_reported": d2[0] == "fixed",
           "p_miss_history": history,
           "weather": weather_lines(tick, tick.trains[j["leg1"]["train_no"]], tick.run(j["leg1"]["train_no"], j["leg1"]["journey_date"]))[0]}
    if st["state"] == "ENDED":
        new.pop("gsi1pk", None)  # leaves the active-journeys index
    note = None
    if kind:
        new["notify_count"] = j.get("notify_count", 0) + 1
        subject, body = message(kind, j, tick, a, plan_b, alts)
        note = {"pk": j["pk"], "sk": f"NOTIFY#{new['notify_count']:04d}", "kind": kind, "user_id": j["user_id"],
                "email_hash": store.email_hash(j["email"]) if j.get("email") else None,
                "subject": subject, "message": body, "as_of_ts": tick.as_of, "delivery_status": "PENDING",
                "expires_at": j.get("expires_at")}
    return new, note


def handler(event, context):
    table = boto3.resource("dynamodb").Table(os.environ["TABLE"])
    as_of = int(event["detail"]["as_of_ts"])
    tick = Tick(table, as_of)
    journeys, kw = [], {"IndexName": "gsi1", "KeyConditionExpression": Key("gsi1pk").eq("ACTIVE")}
    while True:
        page = table.query(**kw)
        journeys += page["Items"]
        if "LastEvaluatedKey" not in page:
            break
        kw["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    done = {"evaluated": 0, "emails": 0, "skipped": 0, "failed": 0}
    for raw in journeys:
        j = store.from_item(raw)
        if j.get("last_eval_ts") is not None and j["last_eval_ts"] >= as_of:
            done["skipped"] += 1  # a repeated or late tick
            continue
        try:
            new, note = evaluate(tick, j)
        except Exception:  # one bad journey must not stop the others; the error is raised after the loop
            traceback.print_exc()
            done["failed"] += 1
            continue
        # table.meta.client serializes plain Python values itself (as the Table methods do)
        ops = [{"Put": {"TableName": table.name, "Item": store.to_item(new),
                        "ConditionExpression": "version = :v AND (attribute_not_exists(last_eval_ts) OR last_eval_ts < :t)",
                        "ExpressionAttributeValues": {":v": j["version"], ":t": as_of}}}]
        if note:
            ops.append({"Put": {"TableName": table.name, "Item": store.to_item(note), "ConditionExpression": "attribute_not_exists(pk)"}})
        try:
            table.meta.client.transact_write_items(TransactItems=ops)
        except table.meta.client.exceptions.TransactionCanceledException:
            done["skipped"] += 1  # another evaluation of this tick won
            continue
        done["evaluated"] += 1
        done["emails"] += bool(note)
    if done["failed"]:  # Lambda error -> alarm and retry; the retry skips journeys already evaluated
        raise RuntimeError(f"tick {as_of}: {done}")
    return done
