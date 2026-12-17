"""GTFS-Realtime TripUpdates adapter skeleton (§3, Phase 2)."""

from __future__ import annotations

from typing import Any

from fogmode.types import StopObservation, TrainObservation


def parse_gtfsrt_feed(raw_bytes: bytes, received_ts: int) -> tuple[int, list[TrainObservation]]:
    """Parse a GTFS-RT FeedMessage protobuf into (feed_header_ts, list[TrainObservation])."""
    try:
        from google.transit import gtfs_realtime_pb2  # type: ignore[import-untyped]
    except ImportError as exc:
        raise RuntimeError("gtfs-realtime-bindings is required for live GTFS-RT parsing") from exc

    feed = gtfs_realtime_pb2.FeedMessage()
    feed.ParseFromString(raw_bytes)
    header_ts = int(feed.header.timestamp) if feed.header.timestamp else received_ts

    observations: list[TrainObservation] = []
    for entity in feed.entity:
        if not entity.HasField("trip_update"):
            continue
        tu = entity.trip_update
        trip_id = tu.trip.trip_id
        obs_ts = int(tu.timestamp) if tu.timestamp else header_ts
        cancelled = tu.trip.schedule_relationship == 3  # CANCELED

        stops: list[StopObservation] = []
        last_delay: int | None = None
        for stu in tu.stop_time_update:
            skipped = stu.schedule_relationship == 1  # SKIPPED
            arr_d = int(stu.arrival.delay) if stu.HasField("arrival") and stu.arrival.HasField("delay") else last_delay
            dep_d = int(stu.departure.delay) if stu.HasField("departure") and stu.departure.HasField("delay") else arr_d
            if dep_d is not None:
                last_delay = dep_d
            elif arr_d is not None:
                last_delay = arr_d

            arr_t = int(stu.arrival.time) if stu.HasField("arrival") and stu.arrival.time and stu.arrival.time <= received_ts else None
            dep_t = int(stu.departure.time) if stu.HasField("departure") and stu.departure.time and stu.departure.time <= received_ts else None

            plat: str | None = None
            if stu.HasField("stop_time_properties") and stu.stop_time_properties.assigned_stop_id:
                plat = stu.stop_time_properties.assigned_stop_id

            stops.append(
                StopObservation(
                    seq=int(stu.stop_sequence),
                    arr_delay_sec=arr_d,
                    dep_delay_sec=dep_d,
                    arr_actual_ts=arr_t,
                    dep_actual_ts=dep_t,
                    skipped=skipped,
                    platform=plat,
                )
            )
        observations.append(
            TrainObservation(
                train_key=trip_id,
                observed_ts=obs_ts,
                received_ts=received_ts,
                cancelled=cancelled,
                stops=stops,
            )
        )
    return header_ts, observations


def observation_from_dict(d: dict[str, Any]) -> TrainObservation:
    """Hydrate TrainObservation from JSON/replay step dict."""
    stops = [
        StopObservation(
            seq=int(s["seq"]),
            arr_delay_sec=s.get("arr_delay_sec"),
            dep_delay_sec=s.get("dep_delay_sec"),
            arr_actual_ts=s.get("arr_actual_ts"),
            dep_actual_ts=s.get("dep_actual_ts"),
            skipped=bool(s.get("skipped", False)),
            platform=s.get("platform"),
        )
        for s in d.get("stops", [])
    ]
    return TrainObservation(
        train_key=str(d["train_key"]),
        observed_ts=int(d["observed_ts"]),
        received_ts=int(d["received_ts"]),
        cancelled=bool(d.get("cancelled", False)),
        stops=stops,
    )
