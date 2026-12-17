"""Indian Railways adapter converting NTES/replay JSON payloads into TrainObservation."""

from __future__ import annotations

from typing import Any

from fogmode.adapters.gtfsrt import observation_from_dict
from fogmode.types import TrainObservation


def parse_indian_rail_step(step: dict[str, Any]) -> tuple[int, bool, int, list[TrainObservation]]:
    """Parse one feed_steps.jsonl step into (as_of_ts, fetch_ok, feed_header_ts, observations)."""
    as_of_ts = int(step["as_of_ts"])
    fetch_ok = bool(step.get("fetch_ok", True))
    header_ts = int(step.get("feed_header_ts", as_of_ts))
    observations = [observation_from_dict(o) for o in step.get("observations", [])]
    return as_of_ts, fetch_ok, header_ts, observations
