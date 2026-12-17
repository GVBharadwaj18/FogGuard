"""EvaluateFn Lambda handler skeleton (§3.3): runs assess_risk + apply_policy on TelemetryIngested."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from fogmode.model import DelayQuantileModel
from fogmode.params import load_params

_MODEL: DelayQuantileModel | None = None


def _get_model() -> DelayQuantileModel | None:
    global _MODEL
    if os.environ.get("MODEL_ENABLED", "false").lower() != "true":
        return None
    if _MODEL is None:
        model_path = Path(__file__).resolve().parents[2] / "model" / "delay_quantiles.json"
        if model_path.exists():
            _MODEL = DelayQuantileModel.from_file(model_path)
    return _MODEL


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    detail = event.get("detail", event)
    as_of_ts = int(detail["as_of_ts"])
    feed_status = str(detail.get("feed_status", "OK"))
    _ = load_params()
    _ = _get_model()

    # TODO (Phase 3):
    # 1. Query gsi1 for ACTIVE journeys with gsi1sk <= f"{as_of_ts:010d}#~"
    # 2. Batch-read train SCHED/STATE and STATION items, plus ROUTE plan-B candidates
    # 3. Call assess_risk(...) -> apply_policy(...)
    # 4. Conditional TransactWriteItems: update JOURNEY#.../META (+ put NOTIFY#nnnn when notifying)
    result = {
        "as_of_ts": as_of_ts,
        "feed_status": feed_status,
        "journeys_evaluated": 0,
        "notifications_decided": 0,
    }
    print(json.dumps(result))
    return result
