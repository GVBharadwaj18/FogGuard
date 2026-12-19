"""Phase 7. Lambda handlers on a mocked AWS (moto): repeat-safe ticks, one email per NOTIFY item, the API's checks.

A tiny hand-made network: leg 1 (12001) reports 90 min late before CNB, so the change to leg 2 (12002) is missed and
12003 is the plan B. Real trains are covered by eval/backtest.py, which runs the same core code.
"""
import datetime as dt
import json
import os
import types

import boto3
import pytest

moto = pytest.importorskip("moto")
os.environ.update(AWS_DEFAULT_REGION="ap-south-1", AWS_ACCESS_KEY_ID="test", AWS_SECRET_ACCESS_KEY="test",
                  TABLE="fogmode", BUCKET="replay-test", BUS="fogmode-bus")

from fogmode import store  # noqa: E402
from functions.evaluate import app as evaluate  # noqa: E402
from functions.ingest import app as ingest  # noqa: E402
from functions.journey_api import app as api  # noqa: E402
from functions.notify import app as notify  # noqa: E402

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
DATE = "2026-01-25"
MID = int(dt.datetime(2026, 1, 25, tzinfo=IST).timestamp())
CTX = types.SimpleNamespace(aws_request_id="req-1")


def stop(code, dist, sched):
    return {"code": code, "name": code, "dist_km": dist, "sched_min": sched, "cell_id": "26.50_80.25"}


TRAINS = {
    "12001": {"type_code": "SF-TRAINS", "last_station_no": 5, "hub_sn": 3, "cnb_arr_min": 240, "cnb_dep_min": 245,
              "stops": {1: stop("AAA", 0, 0), 2: stop("BBB", 100, 120), 3: stop("CNB", 200, 240)}},
    "12002": {"type_code": "SF-TRAINS", "last_station_no": 6, "hub_sn": 4, "cnb_arr_min": 265, "cnb_dep_min": 270,
              "stops": {3: stop("XXX", 0, 200), 4: stop("CNB", 80, 265), 5: stop("ETW", 220, 370)}},
    "12003": {"type_code": "SF-TRAINS", "last_station_no": 4, "hub_sn": 2, "cnb_arr_min": 395, "cnb_dep_min": 400,
              "stops": {1: stop("YYY", 0, 300), 2: stop("CNB", 90, 395), 3: stop("ETW", 230, 500)}},
}
REPORTS = [("12001", 1, 0, 5), ("12001", 2, 90, 210), ("12002", 3, 0, 200), ("12002", 4, 0, 265),
           ("12003", 1, 0, 300), ("12001", 3, 120, 360)]  # (train, station_no, delay, minutes after midnight)


@pytest.fixture
def aws():
    with moto.mock_aws():
        db = boto3.resource("dynamodb")
        db.create_table(TableName="fogmode", BillingMode="PAY_PER_REQUEST",
                        AttributeDefinitions=[{"AttributeName": a, "AttributeType": "S"} for a in ("pk", "sk", "gsi1pk", "gsi1sk")],
                        KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
                        GlobalSecondaryIndexes=[{"IndexName": "gsi1", "Projection": {"ProjectionType": "ALL"},
                                                 "KeySchema": [{"AttributeName": "gsi1pk", "KeyType": "HASH"},
                                                               {"AttributeName": "gsi1sk", "KeyType": "RANGE"}]}])
        t = db.Table("fogmode")
        for no, tr in TRAINS.items():
            t.put_item(Item=store.to_item({**store.train_key(no), "train_no": no, "prior": [0, 10, 60], **tr}))
            t.put_item(Item=store.to_item({**store.run_key(no, DATE), "train_no": no, "journey_date": DATE, "midnight_ts": MID,
                                           "holiday_window": 0, "reports": {},
                                           "recent_delay": {sn: 20 for sn in tr["stops"]}, "sched_load": {sn: 3 for sn in tr["stops"]}}))
        for h in range(MID // 3600 * 3600 - 6 * 3600, MID + 12 * 3600, 3600):  # whole UTC hours, like the real data
            t.put_item(Item=store.to_item({**store.weather_key(h), "cells": {"26.50_80.25": [300.0, 4, 9.0, 95.0, 3.0, 0.0]}}))
        t.put_item(Item=store.to_item({**store.CLOCK, "as_of_ts": MID, "version": 0, "last_tick_id": None}))
        s3 = boto3.client("s3")
        s3.create_bucket(Bucket="replay-test", CreateBucketConfiguration={"LocationConstraint": "ap-south-1"})
        lines = [json.dumps({"train_no": no, "journey_date": DATE, "station_no": sn, "delay": d, "event_ts": MID + m * 60})
                 for no, sn, d, m in REPORTS]
        s3.put_object(Bucket="replay-test", Key=f"replay/{DATE}.jsonl", Body="\n".join(lines))
        boto3.client("events").create_event_bus(Name="fogmode-bus")
        os.environ["TOPIC"] = boto3.client("sns").create_topic(Name="fogmode-alerts")["TopicArn"]
        ingest._files.clear()
        evaluate._trains.clear()
        yield t


def call(method, path, body=None, who="arn:aws:iam::111122223333:user/me", key=None):
    ctx = {"http": {"method": method}, "authorizer": {"iam": {"userArn": who}} if who else None}
    ev = {"requestContext": ctx, "rawPath": path, "body": json.dumps(body) if body else None,
          "headers": {"x-fogguard-owner": key} if key else {}}
    return api.handler(ev, CTX)


def post(body, **kw):
    return call("POST", "/journeys", body, **kw)


ME = api.caller({"requestContext": {"authorizer": {"iam": {"userArn": "arn:aws:iam::111122223333:user/me"}}}})
BODY = {"email": "a@example.com", "journey_date": DATE, "leg1_train_no": "12001",
        "leg2_train_no": "12002", "destination_code": "ETW"}


def notes(t, jid):
    items = t.query(KeyConditionExpression="pk = :p AND begins_with(sk, :n)",
                    ExpressionAttributeValues={":p": f"JOURNEY#{jid}", ":n": "NOTIFY#"})["Items"]
    return [store.from_item(i) for i in items]


def tick(t, n=1, tick_id=None):
    out = None
    for _ in range(n):
        out = ingest.handler({"advance_min": 5, "tick_id": tick_id or os.urandom(8).hex()}, CTX)
        evaluate.handler({"detail": {"as_of_ts": out["as_of_ts"]}}, CTX)
    return out


def test_api_validates_and_repeats(aws):
    r = post(BODY)
    assert r["statusCode"] == 201
    jid = json.loads(r["body"])["journey_id"]
    again = post(BODY)
    assert again["statusCode"] == 200 and json.loads(again["body"])["journey_id"] == jid
    assert post({**BODY, "destination_code": "AAA"})["statusCode"] == 400  # not after CNB on leg 2
    assert post({**BODY, "leg2_train_no": "12001"})["statusCode"] == 400
    assert post({**BODY, "journey_date": "2026-01-26"})["statusCode"] == 400  # no run that day
    assert post({**BODY, "email": "nope"})["statusCode"] == 400
    for bad in ({**BODY, "email": ["a@b.c"]}, {**BODY, "transfer_profile": {"x": 1}}, {**BODY, "leg1_train_no": True}):
        assert post(bad)["statusCode"] == 400  # wrong types give 400, never 500
    assert call("POST", "/journeys", None)["statusCode"] == 400
    get = call("GET", f"/journeys/{jid}")
    assert json.loads(get["body"])["state"] == "OK"
    call("DELETE", f"/journeys/{jid}")
    assert "gsi1pk" not in aws.get_item(Key=store.journey_key(jid))["Item"]


def test_same_tick_twice_changes_nothing(aws):
    jid = json.loads(post(BODY)["body"])["journey_id"]
    out = tick(aws, tick_id="t-1")
    j1, run1 = aws.get_item(Key=store.journey_key(jid))["Item"], aws.get_item(Key=store.run_key("12001", DATE))["Item"]
    assert ingest.handler({"advance_min": 5, "tick_id": "t-1"}, CTX)["skipped"]
    assert evaluate.handler({"detail": {"as_of_ts": out["as_of_ts"]}}, CTX)["skipped"] == 1
    assert aws.get_item(Key=store.CLOCK)["Item"]["as_of_ts"] == out["as_of_ts"]
    assert aws.get_item(Key=store.journey_key(jid))["Item"] == j1
    assert aws.get_item(Key=store.run_key("12001", DATE))["Item"] == run1


def test_missed_connection_end_to_end(aws):
    jid = json.loads(post(BODY)["body"])["journey_id"]
    tick(aws, n=12 * 6)  # 6 replay hours
    j = store.from_item(aws.get_item(Key=store.journey_key(jid))["Item"])
    assert j["state"] == "ENDED" and j["end_reason"] == "MISSED" and "gsi1pk" not in j
    ns = notes(aws, jid)
    assert ns[-1]["kind"] == "MISSED" and [n["kind"] for n in ns].count("MISSED") == 1
    assert "Plan B: train 12003 departs 06:40" in ns[-1]["message"]
    assert "Dense fog" in ns[-1]["message"]  # 300 m visibility in the fixture


def stream_record(note):
    return {"Records": [{"eventName": "INSERT", "dynamodb": {"Keys": {"pk": {"S": note["pk"]}, "sk": {"S": note["sk"]}}}}]}


def test_one_notify_item_one_email(aws, monkeypatch):
    jid = json.loads(post(BODY)["body"])["journey_id"]
    tick(aws, n=12 * 6)
    note = notes(aws, jid)[-1]
    sent = []
    real = boto3.client

    def client(name, **kw):
        c = real(name, **kw)
        if name == "sns":
            c.publish = lambda **a: sent.append(a) or {"MessageId": "m"}
        return c
    monkeypatch.setattr(notify.boto3, "client", client)
    assert notify.handler(stream_record(note), CTX)["sent"] == 1
    assert notify.handler(stream_record(note), CTX)["sent"] == 0  # the stream delivered it twice
    assert len(sent) == 1 and sent[0]["MessageAttributes"]["email_hash"]["StringValue"] == store.email_hash(BODY["email"])
    assert notes(aws, jid)[-1]["delivery_status"] == "SENT"


def test_publish_failure_returns_item_to_pending(aws, monkeypatch):
    jid = json.loads(post(BODY)["body"])["journey_id"]
    tick(aws, n=12 * 6)
    note = notes(aws, jid)[-1]
    real = boto3.client

    def client(name, **kw):
        c = real(name, **kw)
        if name == "sns":
            def boom(**a):
                raise RuntimeError("AccessDenied: sns:Publish")
            c.publish = boom
        return c
    monkeypatch.setattr(notify.boto3, "client", client)
    with pytest.raises(RuntimeError):
        notify.handler(stream_record(note), CTX)
    assert notes(aws, jid)[-1]["delivery_status"] == "PENDING"  # so the stream's retry (then the DLQ) can resend it


def test_journeys_belong_to_the_signed_caller(aws):
    jid = json.loads(post({**BODY, "user_id": "someone-else"})["body"])["journey_id"]  # a body user_id is ignored
    assert aws.get_item(Key=store.journey_key(jid))["Item"]["user_id"] == ME
    other = "arn:aws:iam::111122223333:user/attacker"
    assert call("GET", f"/journeys/{jid}", who=other)["statusCode"] == 404
    assert call("DELETE", f"/journeys/{jid}", who=other)["statusCode"] == 404
    assert aws.get_item(Key=store.journey_key(jid))["Item"]["gsi1pk"] == "ACTIVE"  # still active
    assert call("GET", f"/journeys/{jid}", who=None)["statusCode"] == 401
    assert post(BODY, who=None)["statusCode"] == 401


def test_setting_the_clock_back_drops_future_reports(aws):
    start = store.from_item(aws.get_item(Key=store.CLOCK)["Item"])["as_of_ts"]
    tick(aws, n=12 * 6)
    assert store.from_item(aws.get_item(Key=store.run_key("12001", DATE))["Item"])["reports"]  # reports arrived
    back = dt.datetime.fromtimestamp(start, dt.timezone.utc).isoformat()
    ingest.handler({"set_clock": back, "tick_id": "rewind"}, CTX)
    reps = store.from_item(aws.get_item(Key=store.run_key("12001", DATE))["Item"])["reports"]
    assert all(ts <= start for _, ts in reps.values())  # nothing from the future survives a re-run


def test_two_callers_can_use_the_same_email(aws):
    # SNS refuses a second subscription of one address with a different filter, so the filter is the address
    a = post(BODY, who="arn:aws:iam::111122223333:user/laptop")
    b = post({**BODY, "email": " A@Example.com "}, who="arn:aws:iam::111122223333:user/phone")
    assert a["statusCode"] == 201 and b["statusCode"] == 201
    subs = boto3.client("sns").list_subscriptions_by_topic(TopicArn=os.environ["TOPIC"])["Subscriptions"]
    assert len(subs) == 1 and subs[0]["Endpoint"] == "a@example.com"


def test_browser_guests_are_told_apart_by_their_owner_key(aws):
    guest = "arn:aws:sts::111122223333:assumed-role/fogguard-GuestRole-X/CognitoIdentityCredentials"  # same for all guests
    ka, kb = "a" * 32, "b" * 32
    jid = json.loads(post(BODY, who=guest, key=ka)["body"])["journey_id"]
    assert call("GET", f"/journeys/{jid}", who=guest, key=ka)["statusCode"] == 200
    assert call("GET", f"/journeys/{jid}", who=guest, key=kb)["statusCode"] == 404
    assert call("DELETE", f"/journeys/{jid}", who=guest, key=kb)["statusCode"] == 404
    assert call("GET", f"/journeys/{jid}", who=guest)["statusCode"] == 401  # a guest must send its key
    assert post(BODY, who=guest, key="short")["statusCode"] == 401


def test_get_matches_contract_c3(aws):
    jid = json.loads(post(BODY)["body"])["journey_id"]
    tick(aws, n=12 * 6)
    v = json.loads(call("GET", f"/journeys/{jid}")["body"])
    assert {"journey_id", "state", "end_reason", "as_of", "journey_date", "leg1", "leg2", "p_miss", "p_miss_history",
            "plan_b", "notifications", "email"} <= set(v)
    assert v["as_of"].endswith("+05:30") and v["leg1"]["sched_cnb"].endswith("+05:30")
    assert set(v["leg1"]["delay_min"]) == {"q10", "q50", "q90"} and v["leg1"]["reported_at_cnb"] is False  # ended MISSED before 12001 reached CNB
    assert 0 < len(v["p_miss_history"]) <= 72 and v["notifications"][-1] == {**v["notifications"][-1], "kind": "MISSED"}
    assert v["plan_b"]["train_no"] == "12003" and v["plan_b"]["sched_cnb_dep"].endswith("+05:30")
    assert [a["train_no"] for a in v["alternatives"]] == ["12003"]  # the only later train to ETW in the fixture
    assert v["alternatives"][0]["sched_dest"] == dt.datetime.fromtimestamp(MID + 500 * 60, IST).isoformat()  # ETW at 500 min
    assert v["leg2"]["sched_dest"] == dt.datetime.fromtimestamp(MID + 370 * 60, IST).isoformat()


def test_delete_keeps_a_real_outcome_and_a_cancelled_journey_can_be_registered_again(aws):
    jid = json.loads(post(BODY)["body"])["journey_id"]
    assert call("DELETE", f"/journeys/{jid}")["statusCode"] == 204
    again = post(BODY)
    assert again["statusCode"] == 201 and json.loads(again["body"])["journey_id"] == jid  # cancelled -> fresh copy
    tick(aws, n=12 * 6)
    assert [n["kind"] for n in notes(aws, jid)][-1] == "MISSED"  # NOTIFY numbering did not collide
    call("DELETE", f"/journeys/{jid}")
    assert aws.get_item(Key=store.journey_key(jid))["Item"]["end_reason"] == "MISSED"  # ended journeys keep their outcome


def test_journey_already_over_at_replay_time_is_refused(aws):
    aws.update_item(Key=store.CLOCK, UpdateExpression="SET as_of_ts = :t", ExpressionAttributeValues={":t": MID + 12 * 3600})
    r = post(BODY)
    assert r["statusCode"] == 400 and "already left" in json.loads(r["body"])["error"]


def test_new_email_addresses_are_capped_per_day(aws):
    day = dt.datetime.now(dt.timezone.utc).date().isoformat()
    aws.put_item(Item={"pk": "LIMIT#NEW_EMAILS", "sk": day, "n": api.MAX_NEW_EMAILS_PER_DAY})
    assert post({**BODY, "email": "new@example.com"})["statusCode"] == 429


def test_an_unsubscribed_address_is_subscribed_again(aws):
    post(BODY)
    sns = boto3.client("sns")
    for s in sns.list_subscriptions_by_topic(TopicArn=os.environ["TOPIC"])["Subscriptions"]:
        sns.unsubscribe(SubscriptionArn=s["SubscriptionArn"])  # the email's unsubscribe link
    post({**BODY, "destination_code": "ETW", "transfer_profile": "FAST"}, who="arn:aws:iam::111122223333:user/other")
    assert len(sns.list_subscriptions_by_topic(TopicArn=os.environ["TOPIC"])["Subscriptions"]) == 1


def test_one_broken_journey_does_not_stop_the_others(aws):
    good = json.loads(post(BODY)["body"])["journey_id"]
    aws.put_item(Item=store.to_item({**store.journey_key("bad"), "id": "bad", "gsi1pk": "ACTIVE", "gsi1sk": "x", "version": 0,
                                     "leg1": {"train_no": "99999", "journey_date": DATE}}))
    out = ingest.handler({"advance_min": 5, "tick_id": "t-x"}, CTX)
    with pytest.raises(RuntimeError):
        evaluate.handler({"detail": {"as_of_ts": out["as_of_ts"]}}, CTX)
    assert "last_eval_ts" in aws.get_item(Key=store.journey_key(good))["Item"]


class FakeBedrock:
    def __init__(self, text=None, error=None):
        self.text, self.error, self.calls = text, error, []

    def converse(self, **kw):
        self.calls.append(kw)
        if self.error:
            raise self.error
        return {"stopReason": "end_turn", "output": {"message": {"content": [{"text": self.text}]}}}


def test_explain_uses_only_our_facts_and_falls_back_to_them(aws, monkeypatch):
    jid = json.loads(post(BODY)["body"])["journey_id"]
    tick(aws, n=12 * 6)
    ask = lambda: json.loads(call("GET", f"/journeys/{jid}/explain")["body"])
    v = json.loads(call("GET", f"/journeys/{jid}")["body"])
    assert v["weather"].startswith("Dense fog on its route: visibility 300 m")
    facts = "\n".join(api.facts(v))
    assert "You most likely missed train 12002" in facts and "Plan B: train 12003" in facts

    fake = FakeBedrock(error=api.ClientError({"Error": {"Code": "AccessDeniedException", "Message": "no"}}, "Converse"))
    monkeypatch.setattr(api, "bedrock", lambda: fake)
    assert ask() == {"text": " ".join(api.facts(v)), "source": "template", "as_of": v["as_of"]}

    fake.error, fake.text = None, "Fog slowed your first train, so you will miss the 04:30 train; it is 99% sure."
    assert ask()["source"] == "template"  # 99 is a number the facts don't have
    fake.text = "Dense fog slowed train 12001, so you most likely missed train 12002. Train 12003 is your plan B."
    assert ask() == {"text": fake.text, "source": "bedrock", "as_of": v["as_of"]}
    assert fake.calls[-1]["messages"][0]["content"][0]["text"] == facts
    n = len(fake.calls)
    assert ask()["source"] == "bedrock" and len(fake.calls) == n  # cached for this replay time
    assert call("DELETE", f"/journeys/{jid}/explain")["statusCode"] == 405


def clock_now(t):
    return store.from_item(t.get_item(Key=store.CLOCK)["Item"])


def test_demo_loop_replays_the_same_window(aws, monkeypatch):
    lo, hi = MID + 3600, MID + 3600 + 15 * 60
    loop = [dt.datetime.fromtimestamp(x, IST).isoformat() for x in (lo, hi)]
    seen = [ingest.handler({"advance_min": 5, "tick_id": f"t{i}", "loop": loop}, CTX)["as_of_ts"] for i in range(6)]
    assert seen == [lo, lo + 300, lo + 600, hi, lo, lo + 300]  # jumps in, runs to the end, starts again
    assert json.loads(call("GET", "/clock")["body"]) == {"as_of": dt.datetime.fromtimestamp(lo + 300, IST).isoformat(), "loop": loop}
    monkeypatch.setattr(api.time, "time", lambda: clock_now(aws)["ticked_at"] + 600)  # the scheduler stopped
    assert json.loads(call("GET", "/clock")["body"])["loop"] is None
    ingest.handler({"advance_min": 5, "tick_id": "manual"}, CTX)
    assert "loop" not in clock_now(aws)  # a manual tick ends the loop


def test_journey_without_email_shows_its_alerts_on_the_page(aws, monkeypatch):
    r = post({**BODY, "email": ""})
    assert r["statusCode"] == 201 and json.loads(r["body"])["email"] == "none"
    jid = json.loads(r["body"])["journey_id"]
    tick(aws, n=12 * 6)
    note = notes(aws, jid)[-1]
    assert note["email_hash"] is None
    real = boto3.client

    def client(name, **kw):
        c = real(name, **kw)
        c.publish = lambda **a: pytest.fail("no email to send to")
        return c
    monkeypatch.setattr(notify.boto3, "client", client)
    assert notify.handler(stream_record(note), CTX)["sent"] == 0
    v = json.loads(call("GET", f"/journeys/{jid}")["body"])
    assert v["email"] == "none" and v["notifications"][-1]["status"] == "NO_EMAIL"
    assert v["notifications"][-1]["message"] == note["message"] and v["clock"] > v["as_of"]  # the clock moves on after the journey ends


def test_journey_can_be_registered_again_after_the_loop_restarts(aws):
    start = dt.datetime.fromtimestamp(clock_now(aws)["as_of_ts"], IST).isoformat()
    jid = json.loads(post(BODY)["body"])["journey_id"]
    tick(aws, n=12 * 6)
    assert post(BODY)["statusCode"] == 400  # train 2 has left at this replay time
    ingest.handler({"set_clock": start, "tick_id": "loop-again"}, CTX)
    assert call("POST", f"/journeys/{jid}/restart", key=None)["statusCode"] == 201  # same email, no form to fill
    j = store.from_item(aws.get_item(Key=store.journey_key(jid))["Item"])
    assert j["state"] != "ENDED" and j.get("last_eval_ts") is None and j["notify_count"] > 0  # fresh, NOTIFY keys stay unique
    assert j["email"] == BODY["email"] and json.loads(call("GET", f"/journeys/{jid}")["body"])["notifications"] == []
    assert json.loads(call("POST", f"/journeys/{jid}/restart")["body"])["note"] == "journey already registered"
    assert call("POST", f"/journeys/{jid}/restart", who="arn:aws:iam::111122223333:user/other")["statusCode"] == 404
