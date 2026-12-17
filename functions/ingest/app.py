"""IngestFn Lambda handler skeleton (§3.3): LIVE and REPLAY telemetry ingestion."""

from __future__ import annotations

import json
import os
import time
from typing import Any

from fogmode.adapters.indian_rail import parse_indian_rail_step
from fogmode.params import load_params
from fogmode.state import apply_observation, update_feed_health
from fogmode.types import FeedHealth, TrainState


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    mode = event.get("mode", "LIVE")
    params = load_params()
    feed_id = os.environ.get("FEED_ID", "main")

    if mode == "REPLAY":
        as_of_ts, fetch_ok, header_ts, observations = parse_indian_rail_step(event)
    else:
        as_of_ts = int(time.time())
        fetch_ok = False
        header_ts = as_of_ts
        observations = []
        # TODO (Phase 2): Fetch GTFS-RT/NTES feed, archive raw snapshot to RAW_BUCKET, parse_gtfsrt_feed

    # Skeleton state application (Phase 2 replaces in-memory stubs with DynamoDB batch read/conditional write)
    updated, rejected = 0, 0
    for obs in observations:
        _, accepted = apply_observation(TrainState(train_key=obs.train_key), obs, params)
        if accepted:
            updated += 1
        else:
            rejected += 1

    health = update_feed_health(FeedHealth(feed_id=feed_id), as_of_ts, fetch_ok, header_ts, params)
    detail = {
        "schema_version": 1,
        "ingest_run_id": f"{feed_id}#{as_of_ts}",
        "mode": mode,
        "feed_id": feed_id,
        "as_of_ts": as_of_ts,
        "feed_status": health.status,
        "trains_updated": updated,
        "trains_rejected_stale": rejected,
    }
    # TODO (Phase 2): PutEvents TelemetryIngested to EVENT_BUS_NAME even on fetch failure
    print(json.dumps({"event": "TelemetryIngested", "detail": detail}))
    return detail
