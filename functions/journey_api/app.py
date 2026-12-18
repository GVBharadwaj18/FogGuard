"""JourneyApiFn (Function URL, AWS_IAM): POST/GET/DELETE /journeys, exactly as contract C3 (docs/team/README.md).

POST /journeys {email, journey_date, leg1_train_no, leg2_train_no, destination_code, transfer_profile}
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

from fogmode import store
from fogmode.policy import new_state

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
PROFILES = {"FAST", "STANDARD", "STEP_FREE"}
TTL_S = 3 * 86400
MAX_NEW_EMAILS_PER_DAY = 50  # SNS sends a confirmation to every new address: cap it so the API can't be used to spam
OWNER_KEY = re.compile(r"[A-Za-z0-9_-]{32,128}")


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
    need = ["user_id", "email", "journey_date", "leg1_train_no", "leg2_train_no", "destination_code"]
    if bad := [k for k in need + ["transfer_profile"] if not isinstance(b.get(k) or "", (str, int)) or isinstance(b.get(k), bool)]:
        return None, f"must be text: {', '.join(bad)}"
    if missing := [k for k in need if not str(b.get(k) or "").strip()]:
        return None, f"missing: {', '.join(missing)}"
    if len(str(b["email"]).strip()) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", str(b["email"]).strip()):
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
            return {"user_id": b["user_id"], "email": str(b["email"]).strip().lower(), "profile": profile, "dest": dest,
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
    if old and old.get("end_reason") != "CANCELLED":
        return resp(200, {"journey_id": jid, "leg2_journey_date": j["leg2"]["journey_date"], "note": "journey already registered"})
    expires = int(time.time()) + TTL_S
    h = store.email_hash(j["email"])
    status = subscription(sns, table, h)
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
    notes = table.query(KeyConditionExpression=Key("pk").eq(f"JOURNEY#{j['id']}") & Key("sk").begins_with("NOTIFY#"))["Items"]
    return {"journey_id": j["id"], "state": j["state"], "end_reason": j.get("end_reason"),
            "as_of": iso(j.get("last_eval_ts") or (get(store.CLOCK) or {}).get("as_of_ts")),
            "journey_date": j["leg1"]["journey_date"], "destination_code": j["dest"], "transfer_profile": j["profile"],
            "leg1": leg(1, "cnb_arr_min"), "leg2": leg(2, "cnb_dep_min"),
            "p_miss": j.get("last_p_miss"),
            "p_miss_history": [{"as_of": iso(t), "p_miss": p} for t, p in j.get("p_miss_history") or []],
            "plan_b": pb and {"train_no": pb["train_no"], "name": get(store.train_key(pb["train_no"])).get("name"),
                              "sched_cnb_dep": iso(pb["sched_dep_ts"]), "p_make": pb["p_make"]},
            "notifications": [{"kind": n["kind"], "created_at": iso(int(n["as_of_ts"])), "status": n["delivery_status"]}
                              for n in sorted(notes, key=lambda n: n["sk"])],
            "email": subscription(sns, table, store.email_hash(j["email"])) or "unsubscribed"}


def handler(event, context):
    table, sns = boto3.resource("dynamodb").Table(os.environ["TABLE"]), boto3.client("sns")
    method, path = event["requestContext"]["http"]["method"], event.get("rawPath", "/").rstrip("/")
    owner = caller(event)
    if not owner:
        return resp(401, {"error": "signed request required"})
    if method == "POST" and path == "/journeys":
        try:
            body = event.get("body") or "{}"
            b = json.loads(base64.b64decode(body).decode() if event.get("isBase64Encoded") else body)
        except ValueError:  # bad JSON, bad base64 or bad UTF-8
            b = None
        if not isinstance(b, dict):
            return resp(400, {"error": "body must be a JSON object"})
        return create(table, sns, {**b, "user_id": owner})
    m = re.fullmatch(r"/journeys/([0-9a-f]{16})", path)
    if not m:
        return resp(404, {"error": "not found"})
    key = store.journey_key(m.group(1))
    item = table.get_item(Key=key).get("Item")
    if not item or item.get("user_id") != owner:  # someone else's journey looks the same as a missing one
        return resp(404, {"error": "no such journey"})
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
