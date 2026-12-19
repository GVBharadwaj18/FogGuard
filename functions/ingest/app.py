"""IngestFn: advance the replay clock, apply replay events to RUN states, publish TickIngested. design.md §7.5.

Event: {"advance_min": 5, "tick_id": "..."} (normal tick) or {"set_clock": "2026-01-25T06:00:00+05:30", "tick_id": "..."}.
The scheduler adds "loop": [start, end] (ISO): the demo loop. A tick that would leave [start, end] sets the clock to start,
so the same foggy morning replays for whoever opens the site. The loop is kept on the clock item for GET /clock.
A tick_id already applied changes nothing (the scheduler passes its execution id; retries reuse the request id).
"""
import datetime as dt
import json
import os
import time

import boto3
from boto3.dynamodb.conditions import Attr

from fogmode import store

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
LOOKBACK_S, NETWORK_S = 3 * 86400, 3600
_files = {}  # replay files never change, so a warm container keeps them


def _aws():
    return (boto3.resource("dynamodb").Table(os.environ["TABLE"]), boto3.client("s3"), boto3.client("events"))


def read_day(s3, day):
    if day not in _files:
        try:
            body = s3.get_object(Bucket=os.environ["BUCKET"], Key=f"replay/{day}.jsonl")["Body"].read().decode()
        except s3.exceptions.NoSuchKey:
            body = ""  # past the end of the replay
        _files[day] = [json.loads(line) for line in body.splitlines() if line]
    return _files[day]


def events_between(s3, lo, hi):
    """Replay reports with lo < event_ts <= hi."""
    days, d = [], dt.datetime.fromtimestamp(lo, IST).date()
    while d <= dt.datetime.fromtimestamp(hi, IST).date():
        days.append(d.isoformat())
        d += dt.timedelta(days=1)
    return [e for day in days for e in read_day(s3, day) if lo < e["event_ts"] <= hi]


def rewind(table, new):
    """The clock moved back (a demo re-run): drop every report after the new time, so no journey sees the future."""
    kw = {"FilterExpression": Attr("pk").begins_with("RUN#"), "ProjectionExpression": "pk, sk, reports"}
    dropped = 0
    while True:
        page = table.scan(**kw)
        for it in page["Items"]:
            late = [sn for sn, (_, ts) in (it.get("reports") or {}).items() if ts > new]
            if late:
                names = {f"#s{k}": sn for k, sn in enumerate(late)}
                table.update_item(Key={"pk": it["pk"], "sk": it["sk"]}, ExpressionAttributeNames=names,
                                  UpdateExpression="REMOVE " + ", ".join(f"reports.{n}" for n in names))
                dropped += len(late)
        if "LastEvaluatedKey" not in page:
            return dropped
        kw["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def handler(event, context):
    table, s3, events = _aws()
    tick_id = event.get("tick_id") or context.aws_request_id
    clock = store.from_item(table.get_item(Key=store.CLOCK)["Item"])
    if clock.get("last_tick_id") == tick_id:
        return {"skipped": "tick already applied", "as_of_ts": clock["as_of_ts"]}
    old = clock["as_of_ts"]
    loop = event.get("loop") if all(event.get("loop") or [None]) else None
    if loop:
        a, b = (int(dt.datetime.fromisoformat(x).timestamp()) for x in loop)
        if not a <= old + int(event.get("advance_min", 5)) * 60 <= b:
            event = {**event, "set_clock": loop[0]}  # outside the loop, or at its end: start it again
    if "set_clock" in event:
        new = int(dt.datetime.fromisoformat(event["set_clock"]).timestamp())
        lo = new - LOOKBACK_S
        if new < old:
            rewind(table, new)
    else:
        new = old + int(event.get("advance_min", 5)) * 60
        lo = old
    evs = events_between(s3, lo, new)
    for e in evs:  # setting one station's report is idempotent, so a repeated tick is harmless
        try:
            table.update_item(Key=store.run_key(e["train_no"], e["journey_date"]),
                              UpdateExpression="SET reports.#sn = :v", ExpressionAttributeNames={"#sn": str(e["station_no"])},
                              ExpressionAttributeValues={":v": store.to_item([e["delay"], e["event_ts"]])},
                              ConditionExpression=Attr("pk").exists())
        except table.meta.client.exceptions.ConditionalCheckFailedException:
            pass  # a run outside the loaded range
    # reports of the last hour, for network_delay_60m
    net = store.from_item(table.get_item(Key=store.NETWORK).get("Item", {"events": []}))["events"]
    seen = {(r, sn) for _, _, r, sn in net}
    net += [[e["event_ts"], e["delay"], f"{e['train_no']}#{e['journey_date']}", e["station_no"]] for e in evs
            if (f"{e['train_no']}#{e['journey_date']}", e["station_no"]) not in seen]
    net = [x for x in net if new - NETWORK_S < x[0] <= new]
    table.put_item(Item=store.to_item({**store.NETWORK, "events": net}))
    values = {":n": new, ":v1": clock["version"] + 1, ":t": tick_id, ":w": int(time.time())}
    if loop:
        values[":l"] = loop
    table.update_item(Key=store.CLOCK, ConditionExpression=Attr("version").eq(clock["version"]), ExpressionAttributeValues=values,
                      UpdateExpression="SET as_of_ts = :n, version = :v1, last_tick_id = :t, ticked_at = :w"
                      + (", #l = :l" if loop else " REMOVE #l"), ExpressionAttributeNames={"#l": "loop"})
    events.put_events(Entries=[{"EventBusName": os.environ["BUS"], "Source": "fogmode.ingest", "DetailType": "TickIngested",
                                "Detail": json.dumps({"as_of_ts": new})}])
    return {"as_of_ts": new, "events": len(evs)}
