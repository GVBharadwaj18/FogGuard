"""Phase 8. Run the demo scenarios (build/demo_scenarios.json, from eval/pick_demo.py) on the deployed stack, fast.

  python scripts/replay_fast.py --email you@example.com [--only S3] [--assert]

For each scenario: register the journey through the API (an earlier run's copy is deleted first), set the replay clock to
the scenario's start, then advance 5 replay minutes at a time until the journey ends. Each tick invokes IngestFn and then
EvaluateFn directly, so ticks are evaluated in order; the copy EventBridge also triggers is skipped as already evaluated.
--assert checks the email kinds and the end against the expected ones, and that every NOTIFY item was SENT.
Needs AWS credentials for the stack (see README "Deploy").
"""
import argparse
import json
import pathlib
import sys
import time

import boto3
from boto3.dynamodb.conditions import Key

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from fogmode import store  # noqa: E402
from scripts.fogmode_cli import call  # noqa: E402
from scripts.stack import output  # noqa: E402

MAX_TICKS = 24 * 12  # a journey ends within a replay day (EXPIRED at the latest)


def invoke(lam, name, payload):
    r = lam.invoke(FunctionName=name, Payload=json.dumps(payload))
    body = json.loads(r["Payload"].read() or b"null")
    if r.get("FunctionError"):
        raise RuntimeError(f"{name} failed: {body}")
    return body


def items(table, jid, prefix):
    cond = Key("pk").eq(f"JOURNEY#{jid}")
    return [store.from_item(i) for i in table.query(KeyConditionExpression=cond & Key("sk").begins_with(prefix) if prefix else cond)["Items"]]


def register(url, table, sc, email):
    body = {k: sc[k] for k in ("journey_date", "leg1_train_no", "leg2_train_no", "destination_code", "transfer_profile")}
    code, res = call(url, "POST", "/journeys", {**body, "email": email})
    if code == 200 and "journey_id" in res:  # registered by an earlier run: start from a clean copy
        with table.batch_writer() as bw:
            for it in items(table, res["journey_id"], ""):
                bw.delete_item(Key={"pk": it["pk"], "sk": it["sk"]})
        code, res = call(url, "POST", "/journeys", {**body, "email": email})
    if code != 201:
        raise RuntimeError(f"register failed: {code} {res}")
    if res["leg2_journey_date"] != sc["leg2_journey_date"]:
        raise RuntimeError(f"the API picked leg 2 on {res['leg2_journey_date']}, the scenario has {sc['leg2_journey_date']}")
    return res["journey_id"]


def run(name, sc, email, check, lam, table, fns, url):
    print(f"\n{name}: train {sc['leg1_train_no']} -> {sc['leg2_train_no']} at Kanpur Central on {sc['journey_date']}, "
          f"expected {sc['expected_emails'] or 'no email'} then {sc['expected_end']}")
    t0, n = time.time(), 0
    # clock first: the API refuses a journey whose leg 2 has already left at the replay time
    out = invoke(lam, fns["ingest"], {"set_clock": sc["start"], "tick_id": f"{name}-{t0}"})
    jid = register(url, table, sc, email)
    while True:
        invoke(lam, fns["evaluate"], {"detail": {"as_of_ts": out["as_of_ts"]}})
        j = store.from_item(table.get_item(Key=store.journey_key(jid))["Item"])
        if j["state"] == "ENDED" or n >= MAX_TICKS:
            break
        out = invoke(lam, fns["ingest"], {"advance_min": 5, "tick_id": f"{name}-{jid}-{t0}-{n}"})
        n += 1
    mine = lambda: [x for x in items(table, jid, "NOTIFY#") if int(x["sk"][7:]) > j.get("notify_from", 0)]  # this registration's
    notes = mine()
    for x in notes:
        print(f"  email {x['kind']:9} at replay time {time.strftime('%H:%M', time.gmtime(x['as_of_ts'] + 19800))} IST")
    print(f"  ended {j.get('end_reason')} after {n} ticks ({time.time() - t0:.0f} s)")
    if not check:
        return True
    for _ in range(30):  # NotifyFn runs from the DynamoDB stream, a few seconds behind
        if all(x["delivery_status"] == "SENT" for x in mine()):
            break
        time.sleep(2)
    got = [x["kind"] for x in notes]
    sent = all(x["delivery_status"] == "SENT" for x in mine())
    ok = got == sc["expected_emails"] and j.get("end_reason") == sc["expected_end"] and sent
    print(f"  {'PASS' if ok else 'FAIL'}: emails {got}, end {j.get('end_reason')}, all sent: {sent}")
    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--email", required=True)
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--assert", dest="check", action="store_true")
    a = ap.parse_args()
    scenarios = json.loads((ROOT / "build" / "demo_scenarios.json").read_text())
    lam, table = boto3.client("lambda"), boto3.resource("dynamodb").Table(output("TableName"))
    fns, url = {"ingest": output("IngestFnName"), "evaluate": output("EvaluateFnName")}, output("ApiUrl")
    c = store.from_item(table.get_item(Key=store.CLOCK)["Item"])
    if c.get("loop") and time.time() - c.get("ticked_at", 0) < 150:  # it would move the clock under us every minute
        sys.exit("The demo loop is running (deployed with -Demo). Deploy without it first: powershell -File scripts/deploy.ps1")
    results = {n: run(n, sc, a.email, a.check, lam, table, fns, url) for n, sc in scenarios.items() if not a.only or n in a.only}
    if a.check:
        print("\n" + ", ".join(f"{n} {'PASS' if ok else 'FAIL'}" for n, ok in results.items()))
        sys.exit(0 if all(results.values()) else 1)


if __name__ == "__main__":
    main()
