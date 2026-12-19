"""JourneyApiFn (Function URL, AWS_IAM): POST/GET/DELETE /journeys and GET /journeys/{id}/explain, exactly as contract C3 (docs/team/README.md).

POST /journeys {email, journey_date, leg1_train_no, leg2_train_no, destination_code, transfer_profile}  (email optional)
POST /journeys/{id}/restart: register the same journey again (same email) once the demo loop has started again.
GET /clock: the replay time, and the demo loop while the scheduler is running it.
The owner (user_id) is the signed caller, never a body field: a caller can only see, change and get alerts for its own journeys.
journey_date is leg 1's start date. Leg 2's run is the one that leaves CNB 10 min - 6 h after leg 1's scheduled arrival.
"""
import base64
import datetime as dt
import hashlib
import json
import os
import re
import time

import boto3
from boto3.dynamodb.conditions import Key
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from fogmode import store
from fogmode.policy import new_state

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
PROFILES = {"FAST", "STANDARD", "STEP_FREE"}
TTL_S = 3 * 86400
LOOP_LIVE_S = 150  # the scheduler ticks every 60 s: no tick for this long means the demo loop is off
MAX_NEW_EMAILS_PER_DAY = 50  # SNS sends a confirmation to every new address: cap it so the API can't be used to spam
OWNER_KEY = re.compile(r"[A-Za-z0-9_-]{32,128}")
MODEL = os.environ.get("MODEL_ID", "apac.amazon.nova-lite-v1:0")
SYSTEM = ("You explain a train connection alert to a passenger in plain, calm English. Use only the facts given. "
          "You may link them (for example fog slowing a train), but add no numbers, times, causes or advice that are not in them. "
          "Write 2 or 3 short sentences. No list, no greeting, no heading.")


def resp(code, body=None):
    if body is None:
        return {"statusCode": code}
    return {"statusCode": code, "headers": {"content-type": "application/json"}, "body": json.dumps(body)}


def iso(ts):
    return None if ts is None else dt.datetime.fromtimestamp(ts, IST).isoformat()


def subscription(sns, table, h):
    """'confirmed', 'pending' or None (never subscribed, or unsubscribed through an email's link)."""
    it = table.get_item(Key=store.email_key(h)).get("Item")
    if not it:
        return None
    try:
        a = sns.get_subscription_attributes(SubscriptionArn=it["subscription_arn"])["Attributes"]
    except sns.exceptions.NotFoundException:
        return None
    return "pending" if a.get("PendingConfirmation") == "true" else "confirmed"


def cnb_ts(date, minutes):
    return int(dt.datetime.combine(dt.date.fromisoformat(date), dt.time(), IST).timestamp()) + round(minutes * 60)


def caller(event):
    """Owner id: the SigV4-verified principal, plus the browser's owner key for Cognito guests.

    A Function URL does not pass the Cognito identity on, so every browser guest has the same principal
    (assumed-role/<GuestRole>/CognitoIdentityCredentials). Each browser therefore sends a random key it made once
    (x-fogguard-owner, 32-128 of [A-Za-z0-9_-]); a guest without one gets None (401). IAM users and roles may omit it.
    """
    who = ((event["requestContext"].get("authorizer") or {}).get("iam") or {}).get("userArn")
    key = (event.get("headers") or {}).get("x-fogguard-owner", "")
    if not who or (key and not OWNER_KEY.fullmatch(key)) or (who.endswith("/CognitoIdentityCredentials") and not key):
        return None
    return hashlib.sha256(f"{who}|{key}".encode()).hexdigest()[:32]


def validate(table, b):
    """Returns (journey fields, None) or (None, error message)."""
    need = ["user_id", "journey_date", "leg1_train_no", "leg2_train_no", "destination_code"]
    if bad := [k for k in need + ["email", "transfer_profile"] if not isinstance(b.get(k) or "", (str, int)) or isinstance(b.get(k), bool)]:
        return None, f"must be text: {', '.join(bad)}"
    if missing := [k for k in need if not str(b.get(k) or "").strip()]:
        return None, f"missing: {', '.join(missing)}"
    email = str(b.get("email") or "").strip().lower() or None  # no email: alerts show on the status page only
    if email and (len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email)):
        return None, "email is not valid"
    profile = b.get("transfer_profile") or "STANDARD"
    if profile not in PROFILES:
        return None, f"transfer_profile must be one of {sorted(PROFILES)}"
    try:
        dt.date.fromisoformat(str(b["journey_date"]))
    except ValueError:
        return None, "journey_date must be YYYY-MM-DD"
    get = lambda key: table.get_item(Key=key).get("Item")
    t1, t2 = (get(store.train_key(str(b[k]).zfill(5))) for k in ("leg1_train_no", "leg2_train_no"))
    if not t1 or not t2:
        return None, "both trains must be in scope (they must stop at Kanpur Central)"
    t1, t2 = store.from_item(t1), store.from_item(t2)
    if t1["train_no"] == t2["train_no"]:
        return None, "leg 1 and leg 2 must be different trains"
    if t1["cnb_arr_min"] is None or t2["cnb_dep_min"] is None:
        return None, "leg 1 must arrive at Kanpur Central and leg 2 must depart from it"
    dest = str(b["destination_code"]).strip().upper()
    if dest not in {s["code"] for sn, s in t2["stops"].items() if int(sn) > t2["hub_sn"]}:
        return None, f"{dest} is not a stop after Kanpur Central on train {t2['train_no']} (within 500 km)"
    if not get(store.run_key(t1["train_no"], b["journey_date"])):
        return None, f"train {t1['train_no']} does not run on {b['journey_date']} in the replay data"
    arr = cnb_ts(b["journey_date"], t1["cnb_arr_min"])
    clock = (get(store.CLOCK) or {}).get("as_of_ts")
    pol = 60 * 10, 6 * 3600  # slack between 10 min and 6 h
    for back in range(-1, 3):
        d2 = (dt.date.fromisoformat(b["journey_date"]) + dt.timedelta(days=-back)).isoformat()
        if pol[0] <= cnb_ts(d2, t2["cnb_dep_min"]) - arr <= pol[1] and get(store.run_key(t2["train_no"], d2)):
            if clock is not None and cnb_ts(d2, t2["cnb_dep_min"]) <= clock:
                return None, f"train {t2['train_no']} has already left Kanpur Central at the replay time ({iso(int(clock))})"
            return {"user_id": b["user_id"], "email": email, "profile": profile, "dest": dest,
                    "leg1": {"train_no": t1["train_no"], "journey_date": b["journey_date"]},
                    "leg2": {"train_no": t2["train_no"], "journey_date": d2}}, None
    return None, f"no run of train {t2['train_no']} leaves Kanpur Central 10 min - 6 h after train {t1['train_no']} arrives"


def create(table, sns, b):
    j, err = validate(table, b)
    if err:
        return resp(400, {"error": err})
    raw = "|".join([j["user_id"], j["leg1"]["train_no"], j["leg1"]["journey_date"], j["leg2"]["train_no"], j["dest"]])
    jid = hashlib.sha256(raw.encode()).hexdigest()[:16]
    old = table.get_item(Key=store.journey_key(jid)).get("Item")
    clock = (table.get_item(Key=store.CLOCK).get("Item") or {}).get("as_of_ts")
    rewound = old and clock is not None and int(old.get("last_eval_ts") or 0) > clock  # the demo loop started again
    if old and old.get("end_reason") != "CANCELLED" and not rewound:
        return resp(200, {"journey_id": jid, "leg2_journey_date": j["leg2"]["journey_date"], "note": "journey already registered"})
    expires = int(time.time()) + TTL_S
    h = store.email_hash(j["email"]) if j["email"] else None
    status = subscription(sns, table, h) if h else "none"
    if status is None:
        day = dt.datetime.now(dt.timezone.utc).date().isoformat()
        try:
            table.update_item(Key={"pk": "LIMIT#NEW_EMAILS", "sk": day}, UpdateExpression="ADD n :one SET expires_at = :x",
                              ConditionExpression="attribute_not_exists(n) OR n < :max",
                              ExpressionAttributeValues={":one": 1, ":max": MAX_NEW_EMAILS_PER_DAY, ":x": expires})
        except table.meta.client.exceptions.ConditionalCheckFailedException:
            return resp(429, {"error": "too many new email addresses today; try again tomorrow or use a confirmed address"})
        # same address + same filter = the same subscription, so a second user or a repeat is not an error
        sub = sns.subscribe(TopicArn=os.environ["TOPIC"], Protocol="email", Endpoint=j["email"], ReturnSubscriptionArn=True,
                            Attributes={"FilterPolicy": json.dumps({"email_hash": [h]})})
        table.put_item(Item={**store.email_key(h), "subscription_arn": sub["SubscriptionArn"], "expires_at": expires})
        status = "pending"
    # a cancelled journey registered again starts fresh, but keeps counting its NOTIFY items (their keys must stay unique)
    item = {**store.journey_key(jid), **j, **new_state(), "id": jid, "version": int(old["version"]) + 1 if old else 0,
            "notify_count": int(old.get("notify_count", 0)) if old else 0,
            "notify_from": int(old.get("notify_count", 0)) if old else 0,  # GET shows only this registration's alerts
            "gsi1pk": "ACTIVE", "gsi1sk": f"{j['leg1']['journey_date']}#{jid}", "expires_at": expires}
    cond = {"ConditionExpression": "version = :v", "ExpressionAttributeValues": {":v": old["version"]}} if old else \
        {"ConditionExpression": "attribute_not_exists(pk)"}
    try:
        table.put_item(Item=store.to_item(item), **cond)
    except table.meta.client.exceptions.ConditionalCheckFailedException:
        return resp(200, {"journey_id": jid, "leg2_journey_date": j["leg2"]["journey_date"], "note": "journey already registered"})
    return resp(201, {"journey_id": jid, "leg2_journey_date": j["leg2"]["journey_date"], "email": status})


def view(table, sns, j):
    """The GET body of contract C3."""
    get = lambda key: store.from_item(table.get_item(Key=key).get("Item") or {})

    def leg(n, sched_field):
        lg = j[f"leg{n}"]
        t, run = get(store.train_key(lg["train_no"])), get(store.run_key(lg["train_no"], lg["journey_date"]))
        q = j.get(f"leg{n}_q")
        return {"train_no": lg["train_no"], "journey_date": lg["journey_date"], "name": t.get("name"),
                "sched_cnb": iso(run["midnight_ts"] + round(t[sched_field] * 60)) if run and t.get(sched_field) is not None else None,
                "reported_at_cnb": bool(j.get(f"leg{n}_reported")),
                "delay_min": dict(zip(("q10", "q50", "q90"), (round(v, 1) for v in q))) if q else None}

    pb = j.get("plan_b")

    def dest_arr(train_no, dep_ts):
        """Scheduled arrival at the journey's destination, from the train's timetable (minutes from its run's start)."""
        t = get(store.train_key(train_no))
        s = next((s for sn, s in (t.get("stops") or {}).items() if s["code"] == j["dest"] and int(sn) > t["hub_sn"]), None)
        return iso(dep_ts + round((s["sched_min"] - t["cnb_dep_min"]) * 60)) if s and dep_ts else None

    l2t, l2run = get(store.train_key(j["leg2"]["train_no"])), get(store.run_key(j["leg2"]["train_no"], j["leg2"]["journey_date"]))
    l2dep = l2run["midnight_ts"] + round(l2t["cnb_dep_min"] * 60) if l2run and l2t.get("cnb_dep_min") is not None else None
    notes = table.query(KeyConditionExpression=Key("pk").eq(f"JOURNEY#{j['id']}") & Key("sk").begins_with("NOTIFY#"))["Items"]
    return {"journey_id": j["id"], "state": j["state"], "end_reason": j.get("end_reason"),
            "as_of": iso(j.get("last_eval_ts") or (get(store.CLOCK) or {}).get("as_of_ts")),
            "journey_date": j["leg1"]["journey_date"], "destination_code": j["dest"], "transfer_profile": j["profile"],
            "leg1": leg(1, "cnb_arr_min"), "leg2": {**leg(2, "cnb_dep_min"), "sched_dest": dest_arr(j["leg2"]["train_no"], l2dep)},
            "p_miss": j.get("last_p_miss"),
            "p_miss_history": [{"as_of": iso(t), "p_miss": p} for t, p in j.get("p_miss_history") or []],
            "plan_b": pb and {"train_no": pb["train_no"], "name": get(store.train_key(pb["train_no"])).get("name"),
                              "sched_cnb_dep": iso(pb["sched_dep_ts"]), "p_make": pb["p_make"]},
            "alternatives": [{"train_no": x["train_no"], "name": get(store.train_key(x["train_no"])).get("name"),
                              "sched_cnb_dep": iso(x["sched_dep_ts"]), "sched_dest": dest_arr(x["train_no"], x["sched_dep_ts"]),
                              "p_make": x["p_make"]} for x in j.get("alternatives") or []],
            "notifications": [{"kind": n["kind"], "created_at": iso(int(n["as_of_ts"])), "status": n["delivery_status"],
                               "subject": n["subject"], "message": n["message"]} for n in sorted(notes, key=lambda n: n["sk"])
                              if int(n["sk"][7:]) > j.get("notify_from", 0)],
            "weather": j.get("weather"), "clock": iso((get(store.CLOCK) or {}).get("as_of_ts")),
            "email": "none" if not j.get("email") else subscription(sns, table, store.email_hash(j["email"])) or "unsubscribed"}


def clock_view(table):
    c = store.from_item(table.get_item(Key=store.CLOCK).get("Item") or {})
    live = c.get("loop") and time.time() - c.get("ticked_at", 0) < LOOP_LIVE_S
    return {"as_of": iso(c.get("as_of_ts")), "loop": c["loop"] if live else None}


def facts(v):
    """The status page's facts as sentences: the template explanation, and all that Bedrock may use."""
    l1, l2, d, pb, p = v["leg1"], v["leg2"], v["leg1"]["delay_min"], v["plan_b"], v["p_miss"]
    tr = lambda x: " ".join(filter(None, ["train", x["train_no"], x["name"]]))
    dep = tr(l2) + (f" ({l2['sched_cnb'][11:16]} from Kanpur Central)" if l2["sched_cnb"] else "")
    out = [{"CONNECTED": f"You made your change to {dep}.", "MISSED": f"You most likely missed {dep}.",
            "EXPIRED": f"Fog Mode stopped watching your change to {dep}.",
            "CANCELLED": f"You stopped watching your change to {dep}."}.get(v["end_reason"])
           or (f"The chance that you miss {dep} is {p:.0%}." if p is not None else f"Your change to {dep} has not been checked yet.")]
    if d and l1["reported_at_cnb"]:
        out.append(f"{'T' + tr(l1)[1:]} reached Kanpur Central {d['q50']:.0f} min late.")
    elif d:
        out.append(f"{'T' + tr(l1)[1:]} is expected about {d['q50']:.0f} min late at Kanpur Central "
                   f"(likely {d['q10']:.0f} to {d['q90']:.0f} min).")
    if v.get("weather"):
        out.append(v["weather"])
    if pb and v["end_reason"] != "CONNECTED":
        out.append(f"Plan B: {tr(pb)} leaves Kanpur Central at {pb['sched_cnb_dep'][11:16]}, "
                   f"with a {pb['p_make']:.0%} chance that you can catch it.")
        more = v.get("alternatives", [])[1:]
        if more:
            out.append("Other reliable trains: " + "; ".join(f"{tr(x)} at {x['sched_cnb_dep'][11:16]}" for x in more) + ".")
    return out


def bedrock():
    return boto3.client("bedrock-runtime", config=Config(connect_timeout=3, read_timeout=8, retries={"max_attempts": 1}))


def explain(table, key, v, cached):
    """{text, source, as_of}: Bedrock rewords the facts once per replay time; the facts themselves are the fallback."""
    if cached and cached.get("as_of") == v["as_of"]:
        return {**cached, "source": "bedrock"}
    lines = facts(v)
    try:
        r = bedrock().converse(modelId=MODEL, system=[{"text": SYSTEM}],
                               messages=[{"role": "user", "content": [{"text": "\n".join(lines)}]}],
                               inferenceConfig={"maxTokens": 220, "temperature": 0.2})
        text = r["output"]["message"]["content"][0]["text"].strip()
        nums = lambda t: {int(n) for n in re.findall(r"\d+", t)}
        # a reply cut short, empty, or with a number the facts don't have is dropped: numbers come from our model only
        if r.get("stopReason") != "end_turn" or not text or len(text) > 700 or not nums(text) <= nums("\n".join(lines)):
            raise ValueError(f"unusable reply ({r.get('stopReason')}): {text[:200]!r}")
    except (BotoCoreError, ClientError, KeyError, IndexError, TypeError, ValueError) as e:
        print(f"explain fallback: {e}")
        return {"text": " ".join(lines), "source": "template", "as_of": v["as_of"]}
    out = {"text": text, "as_of": v["as_of"]}
    table.update_item(Key=key, UpdateExpression="SET #x = :e", ExpressionAttributeNames={"#x": "explain"}, ExpressionAttributeValues={":e": out})
    return {**out, "source": "bedrock"}


def handler(event, context):
    table, sns = boto3.resource("dynamodb").Table(os.environ["TABLE"]), boto3.client("sns")
    method, path = event["requestContext"]["http"]["method"], event.get("rawPath", "/").rstrip("/")
    owner = caller(event)
    if not owner:
        return resp(401, {"error": "signed request required"})
    if method == "GET" and path == "/clock":
        return resp(200, clock_view(table))
    if method == "POST" and path == "/journeys":
        try:
            body = event.get("body") or "{}"
            b = json.loads(base64.b64decode(body).decode() if event.get("isBase64Encoded") else body)
        except ValueError:  # bad JSON, bad base64 or bad UTF-8
            b = None
        if not isinstance(b, dict):
            return resp(400, {"error": "body must be a JSON object"})
        return create(table, sns, {**b, "user_id": owner})
    m = re.fullmatch(r"/journeys/([0-9a-f]{16})(/explain|/restart)?", path)
    if not m:
        return resp(404, {"error": "not found"})
    key = store.journey_key(m.group(1))
    item = table.get_item(Key=key).get("Item")
    if not item or item.get("user_id") != owner:  # someone else's journey looks the same as a missing one
        return resp(404, {"error": "no such journey"})
    if method == "GET" and m.group(2) == "/explain":
        j = store.from_item(item)
        return resp(200, explain(table, key, view(table, sns, j), j.get("explain")))
    if method == "POST" and m.group(2) == "/restart":  # create() starts it fresh only if the clock went back past it
        j = store.from_item(item)
        return create(table, sns, {"user_id": owner, "email": j.get("email"), "journey_date": j["leg1"]["journey_date"],
                                   "leg1_train_no": j["leg1"]["train_no"], "leg2_train_no": j["leg2"]["train_no"],
                                   "destination_code": j["dest"], "transfer_profile": j["profile"]})
    if m.group(2):
        return resp(405, {"error": "method not allowed"})
    if method == "GET":
        return resp(200, view(table, sns, store.from_item(item)))
    if method == "DELETE":
        # bumping version makes an evaluation already in flight fail its condition instead of undoing the cancel;
        # a journey that has already ended keeps its real outcome
        try:
            table.update_item(Key=key, UpdateExpression="SET #s = :e, end_reason = :r, version = version + :one REMOVE gsi1pk",
                              ConditionExpression="#s <> :e", ExpressionAttributeNames={"#s": "state"},
                              ExpressionAttributeValues={":e": "ENDED", ":r": "CANCELLED", ":one": 1})
        except table.meta.client.exceptions.ConditionalCheckFailedException:
            pass
        return resp(204)
    return resp(405, {"error": "method not allowed"})
