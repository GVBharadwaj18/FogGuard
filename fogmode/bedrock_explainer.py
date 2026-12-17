"""Amazon Bedrock explanation helper with deterministic fallback."""

from __future__ import annotations

import json
import os
from typing import Any


def render_deterministic_explanation(context: dict[str, Any]) -> str:
    """Produce a concise, transparent passenger explanation without requiring LLM access."""
    kind = context.get("kind", "AT_RISK")
    p_miss_pct = int(round(float(context.get("p_miss", 0.0)) * 100))
    delay_min = int(round(float(context.get("leg1_delay_p50_sec", 0.0)) / 60.0))
    obs_age_min = int(round(float(context.get("leg1_obs_age_sec", 0.0)) / 60.0))
    hub = context.get("interchange_station_id", "interchange")
    feed_status = context.get("feed_status", "OK")
    vis_m = context.get("visibility_m")

    parts = [f"Connection alert ({kind}) at {hub}: estimated {p_miss_pct}% miss risk."]
    parts.append(f"Leg 1 is currently ~{delay_min} min late.")
    if obs_age_min >= 3:
        parts.append(f"Last live train update was {obs_age_min} min ago.")
    if feed_status != "OK":
        parts.append("Live feed is degraded; using last known position and widened uncertainty.")
    if vis_m is not None and float(vis_m) < 500:
        parts.append(f"Dense fog reported near {hub} (visibility ~{int(float(vis_m))} m).")

    backup = context.get("backup")
    if backup:
        b_pct = int(round(float(backup.get("p_make", 0.0)) * 100))
        plat = backup.get("platform") or "TBA"
        risky = " (tight)" if backup.get("risky") else ""
        parts.append(f"Plan B: train {backup.get('train_key')} from platform {plat} ({b_pct}% catchable{risky}).")
    elif kind in ("AT_RISK", "MISSED"):
        parts.append("No later direct backup service found within the search window.")
    return " ".join(parts)


def explain_alert(context: dict[str, Any]) -> str:
    """Use Amazon Bedrock when BEDROCK_ENABLED=true; otherwise return deterministic template."""
    if os.environ.get("BEDROCK_ENABLED", "false").lower() != "true":
        return render_deterministic_explanation(context)
    try:
        import boto3

        client = boto3.client("bedrock-runtime")
        model_id = os.environ.get("BEDROCK_MODEL_ID", "anthropic.claude-3-haiku-20240307-v1:0")
        prompt = (
            "Write a clear 2-sentence railway passenger alert explaining connection risk, "
            "telemetry staleness/fog if applicable, and the recommended Plan B train:\n"
            + json.dumps(context)
        )
        body = json.dumps({
            "anthropic_version": "bedrock-2023-05-31",
            "max_tokens": 160,
            "messages": [{"role": "user", "content": prompt}],
        })
        resp = client.invoke_model(modelId=model_id, body=body)
        payload = json.loads(resp["body"].read())
        return payload["content"][0]["text"].strip()
    except Exception:
        return render_deterministic_explanation(context)
