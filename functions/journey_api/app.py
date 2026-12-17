"""JourneyApiFn Lambda handler skeleton (§3.3): POST/GET/DELETE /journeys."""

from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Any

USER_RE = re.compile(r"^[a-z0-9_-]{3,32}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
E164_RE = re.compile(r"^\+[1-9]\d{6,14}$")
PROFILES = {"FAST", "STANDARD", "STEP_FREE"}
DATE_RE = re.compile(r"^\d{8}$")
HHMM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def validate_journey_request(body: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if not USER_RE.match(str(body.get("user_id", ""))):
        errors.append("invalid user_id")
    contact = body.get("contact") or {}
    ctype = contact.get("type")
    cval = str(contact.get("value", ""))
    if ctype == "email" and not EMAIL_RE.match(cval):
        errors.append("invalid email contact")
    elif ctype == "sms" and not E164_RE.match(cval):
        errors.append("invalid E.164 phone contact")
    elif ctype not in ("email", "sms"):
        errors.append("contact.type must be email or sms")
    if body.get("transfer_profile") not in PROFILES:
        errors.append("invalid transfer_profile")
    if not DATE_RE.match(str(body.get("service_date", ""))):
        errors.append("service_date must be YYYYMMDD")
    leg1 = body.get("leg1") or {}
    leg2 = body.get("leg2") or {}
    for name, leg in (("leg1", leg1), ("leg2", leg2)):
        if not isinstance(leg, dict) or not leg.get("from_station_id") or not leg.get("to_station_id"):
            errors.append(f"{name} needs from_station_id and to_station_id")
        elif not HHMM_RE.match(str(leg.get("sched_dep_local", ""))):
            errors.append(f"{name}.sched_dep_local must be HH:MM")
    if not leg1.get("to_station_id") or leg1.get("to_station_id") != leg2.get("from_station_id"):
        errors.append("leg2.from_station_id must match leg1.to_station_id")
    return errors


def compute_journey_id(user_id: str, leg1_train_key: str, leg2_train_key: str) -> str:
    digest = hashlib.sha256(f"{user_id}|{leg1_train_key}|{leg2_train_key}".encode("utf-8")).hexdigest()[:12]
    return f"j_{digest}"


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    method = (event.get("requestContext") or {}).get("http", {}).get("method", "GET")
    raw_body = event.get("body") or "{}"
    if len(raw_body.encode("utf-8")) > 4096:
        return {"statusCode": 400, "body": json.dumps({"error": "body exceeds 4 KB"})}

    if method == "POST":
        try:
            body = json.loads(raw_body)
        except json.JSONDecodeError:
            return {"statusCode": 400, "body": json.dumps({"error": "body is not valid JSON"})}
        if not isinstance(body, dict):
            return {"statusCode": 400, "body": json.dumps({"error": "body must be a JSON object"})}
        errs = validate_journey_request(body)
        if errs:
            return {"statusCode": 400, "body": json.dumps({"errors": errs})}
        # TODO (Phase 1): Query DynamoDB ROUTE#<from>#<to>, verify slack in [0, 3h],
        # write JOURNEY#.../META with attribute_not_exists(pk), and subscribe SNS.
        return {
            "statusCode": 202,
            "body": json.dumps({
                "status": "SKELETON_VALIDATED",
                "table": os.environ.get("TABLE_NAME", "fogmode"),
                "user_id": body["user_id"],
            }),
        }

    return {"statusCode": 200, "body": json.dumps({"status": "OK", "method": method})}
