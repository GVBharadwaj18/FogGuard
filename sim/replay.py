"""N-times speed replay driver for data/processed/feed_steps.jsonl (Phase 7)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from functions.ingest.app import lambda_handler as ingest_handler

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(description="Replay Fog Mode feed_steps.jsonl locally.")
    parser.add_argument("--steps", type=Path, default=ROOT / "data" / "processed" / "feed_steps.jsonl")
    parser.add_argument("--limit", type=int, default=5)
    args = parser.parse_args()

    with open(args.steps, "r", encoding="utf-8") as f:
        for idx, line in enumerate(f):
            if idx >= args.limit:
                break
            payload = json.loads(line)
            payload["mode"] = "REPLAY"
            res = ingest_handler(payload, None)
            print(f"[step {idx}] as_of={res['as_of_ts']} status={res['feed_status']} updated={res['trains_updated']}")


if __name__ == "__main__":
    main()
