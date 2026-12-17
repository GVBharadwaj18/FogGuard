"""DynamoDB single-table key builders and store skeleton (§3.4)."""

from __future__ import annotations

import time
from typing import Any

from fogmode.params import load_params


def journey_pk(journey_id: str) -> str:
    return f"JOURNEY#{journey_id}"


def notify_sk(notify_seq: int) -> str:
    return f"NOTIFY#{notify_seq:04d}"


def user_pk(user_id: str) -> str:
    return f"USER#{user_id}"


def train_pk(train_key: str) -> str:
    return f"TRAIN#{train_key}"


def station_pk(station_id: str) -> str:
    return f"STATION#{station_id}"


def route_pk(from_station: str, to_station: str) -> str:
    return f"ROUTE#{from_station}#{to_station}"


def route_sk(sched_dep_ts: int, train_key: str) -> str:
    return f"{sched_dep_ts:010d}#{train_key}"


def feed_pk(feed_id: str) -> str:
    return f"FEED#{feed_id}"


def compute_expires_at(now_ts: int | None = None, params: dict[str, Any] | None = None) -> int:
    ttl_sec = int((params or load_params())["retention_sec"])
    base = int(time.time()) if now_ts is None else int(now_ts)
    return base + ttl_sec
