"""Phase 7. Command-line client for JourneyApiFn, signing requests with your AWS credentials (SigV4).

  python scripts/fogmode_cli.py register --user u1 --email you@example.com --date 2026-01-25 --leg1 12419 --leg2 12034 --dest ETW [--profile STANDARD]
  python scripts/fogmode_cli.py get <journey id>
  python scripts/fogmode_cli.py delete <journey id>
  python scripts/fogmode_cli.py tick [--advance 5 | --set-clock 2026-01-25T06:00:00+05:30]   (invokes IngestFn directly)
--url defaults to the stack's ApiUrl output.
"""
import argparse
import json
import sys
import urllib.error
import urllib.request
import uuid

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
from scripts.stack import output  # noqa: E402


def call(url, method, path, body=None):
    s = boto3.Session()
    data = json.dumps(body).encode() if body is not None else None
    req = AWSRequest(method=method, url=url.rstrip("/") + path, data=data, headers={"content-type": "application/json"})
    SigV4Auth(s.get_credentials(), "lambda", s.region_name).add_auth(req)
    r = urllib.request.Request(req.url, data=data, method=method, headers=dict(req.headers))
    try:
        with urllib.request.urlopen(r) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("register")
    for a in ("user", "email", "date", "leg1", "leg2", "dest"):
        r.add_argument(f"--{a}", required=True)
    r.add_argument("--profile", default="STANDARD", choices=["FAST", "STANDARD", "STEP_FREE"])
    for c in ("get", "delete"):
        sub.add_parser(c).add_argument("id")
    t = sub.add_parser("tick")
    t.add_argument("--advance", type=int, default=5)
    t.add_argument("--set-clock")
    a = ap.parse_args()
    if a.cmd == "tick":
        ev = {"set_clock": a.set_clock} if a.set_clock else {"advance_min": a.advance}
        out = boto3.client("lambda").invoke(FunctionName=output("IngestFnName"),
                                            Payload=json.dumps({**ev, "tick_id": str(uuid.uuid4())}))
        print(out["Payload"].read().decode())
        return
    url = a.url or output("ApiUrl")
    if a.cmd == "register":
        body = {"user_id": a.user, "email": a.email, "journey_date": a.date, "leg1_train_no": a.leg1,
                "leg2_train_no": a.leg2, "destination_code": a.dest, "transfer_profile": a.profile}
        code, res = call(url, "POST", "/journeys", body)
    else:
        code, res = call(url, "GET" if a.cmd == "get" else "DELETE", f"/journeys/{a.id}")
    print(code, json.dumps(res, indent=2))
    sys.exit(0 if code < 400 else 1)


if __name__ == "__main__":
    main()
