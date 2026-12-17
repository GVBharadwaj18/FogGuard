"""NotifyFn Lambda handler skeleton (§3.5): Claim -> Supersede -> Render -> SNS Publish -> Mark SENT."""

from __future__ import annotations

import json
import os
from typing import Any

from fogmode.bedrock_explainer import render_deterministic_explanation


def format_sms_body(context: dict[str, Any]) -> str:
    """Format compact SMS <= 160 chars (§3.5, Phase 4)."""
    text = explain_alert(context)
    return text[:157] + "..." if len(text) > 160 else text


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    detail = event.get("detail", event)
    journey_id = detail["journey_id"]
    notify_seq = int(detail["notify_seq"])
    kind = detail["kind"]

    # TODO (Phase 4):
    # 1. Conditional update on JOURNEY#<id>/NOTIFY#<seq:04d>: PENDING or stale SENDING -> SENDING
    # 2. Supersede check for AT_RISK/BACKUP_CHANGED/RECOVERED if journey.notify_seq > notify_seq
    # 3. Render sms/email via format_sms_body + explain_alert and sns.publish to ALERT_TOPIC_ARN
    # 4. Conditional update -> SENT with sns_message_id
    msg = format_sms_body({"kind": kind, "journey_id": journey_id, "notify_seq": notify_seq})
    out = {
        "status": "SKELETON_READY",
        "topic": os.environ.get("ALERT_TOPIC_ARN", ""),
        "journey_id": journey_id,
        "notify_seq": notify_seq,
        "sms_preview_len": len(msg),
    }
    print(json.dumps(out))
    return out
