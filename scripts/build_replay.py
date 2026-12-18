"""Phase 7. Write the replay's station reports as replay/<IST date of the report>.jsonl and upload them to S3. design.md §7.3.

Each line: {"train_no", "journey_date", "station_no", "delay", "event_ts"}; only runs that load_tables.py loads.
Missing reports stay missing, so the app meets the real gaps.
Run after `sam deploy`: python scripts/build_replay.py [--bucket NAME] [--local-only]
"""
import argparse
import json
import pathlib
import sys

import boto3
import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.load_tables import replay_window  # noqa: E402

OUT = ROOT / "build" / "replay"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bucket", help="default: the stack's ReplayBucket output")
    ap.add_argument("--local-only", action="store_true")
    args = ap.parse_args()
    params = json.loads((ROOT / "config" / "params.json").read_text())
    first_date, _, end_ts = replay_window(params)
    s = pd.read_parquet(ROOT / "data" / "processed" / "stops.parquet",
                        columns=["train_no", "journey_date", "station_no", "delay", "event_ts"])
    s = s[s.delay.notna() & (pd.to_datetime(s.journey_date) >= first_date) & (s.journey_date <= params["split"]["test"][1])
          & (s.event_ts < end_ts)]
    s = s.assign(station_no=s.station_no.astype(int), event_ts=s.event_ts.astype(int)).sort_values("event_ts")
    day = pd.to_datetime(s.event_ts + 19800, unit="s").dt.strftime("%Y-%m-%d")  # IST date
    OUT.mkdir(parents=True, exist_ok=True)
    for d, g in s.groupby(day):
        (OUT / f"{d}.jsonl").write_text("\n".join(json.dumps(r) for r in g.to_dict("records")) + "\n", encoding="utf-8")
    print(f"{len(s):,} reports in {day.nunique()} files under {OUT}")
    if not args.local_only:
        bucket = args.bucket
        if not bucket:
            from scripts.stack import output
            bucket = output("ReplayBucket")
        s3 = boto3.client("s3")
        for f in sorted(OUT.glob("*.jsonl")):
            s3.upload_file(str(f), bucket, f"replay/{f.name}")
        print(f"uploaded to s3://{bucket}/replay/")


if __name__ == "__main__":
    main()
