"""Core unit smoke tests for Fog Mode pure logic, schemas, and Lambda skeleton handlers."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from fogmode.params import load_params
from fogmode.policy import apply_policy, theta_alert
from fogmode.risk import assess_risk
from fogmode.state import apply_observation, update_feed_health
from fogmode.types import (
    FeedHealth,
    Journey,
    StationMeta,
    StopObservation,
    StopSchedule,
    TrainObservation,
    TrainSchedule,
    TrainState,
)
from functions.ingest.app import lambda_handler as ingest_handler
from functions.journey_api.app import validate_journey_request

ROOT = Path(__file__).resolve().parents[1]


def _make_sample_setup() -> tuple[Journey, TrainSchedule, TrainSchedule, StationMeta]:
    l1_sched = TrainSchedule(
        train_key="12004_2025-12-20",
        service_date="2025-12-20",
        route_id="nr-ncr-ecr-fog-belt",
        headsign="CNB",
        stops=[
            StopSchedule(seq=1, station_id="NDLS", stop_id="NDLS_1", platform="1", arr_ts=1000, dep_ts=1000),
            StopSchedule(seq=2, station_id="CNB", stop_id="CNB_3", platform="3", arr_ts=3000, dep_ts=3300),
        ],
    )
    l2_sched = TrainSchedule(
        train_key="12420_2025-12-20",
        service_date="2025-12-20",
        route_id="nr-ncr-ecr-fog-belt",
        headsign="LKO",
        stops=[
            StopSchedule(seq=1, station_id="CNB", stop_id="CNB_4", platform="4", arr_ts=3400, dep_ts=3480),
            StopSchedule(seq=2, station_id="LKO", stop_id="LKO_1", platform="1", arr_ts=4800, dep_ts=4800),
        ],
    )
    station = StationMeta(
        station_id="CNB",
        name="Kanpur Central",
        tz="Asia/Kolkata",
        transfer_p90_default_sec=360.0,
        transfer_p90_by_platform_pair={"3|4": 240.0},
    )
    journey = Journey(
        journey_id="j_0123456789ab",
        user_id="alice",
        service_date="2025-12-20",
        transfer_profile="STANDARD",
        created_ts=500,
        leg1_train_key=l1_sched.train_key,
        leg1_board_seq=1,
        leg1_alight_seq=2,
        leg1_sched_arr_ts=3000,
        leg2_train_key=l2_sched.train_key,
        leg2_board_seq=1,
        leg2_alight_seq=2,
        leg2_sched_dep_ts=3480,
        leg2_sched_arr_ts=4800,
        interchange_station_id="CNB",
        dest_station_id="LKO",
        monitor_from_ts=100,
    )
    return journey, l1_sched, l2_sched, station


class CoreSmokeTests(unittest.TestCase):
    def test_state_clock_cap_and_out_of_order_actuals(self) -> None:
        params = load_params()
        s0 = TrainState(train_key="T1")
        obs_new = TrainObservation(
            train_key="T1",
            observed_ts=2500,  # ahead of received_ts -> capped to 2000
            received_ts=2000,
            stops=[StopObservation(seq=2, arr_delay_sec=180)],
        )
        s1, accepted = apply_observation(s0, obs_new, params)
        self.assertTrue(accepted)
        self.assertEqual(s1.observed_ts, 2000)

        obs_old = TrainObservation(
            train_key="T1",
            observed_ts=1500,
            received_ts=2100,
            stops=[StopObservation(seq=1, arr_actual_ts=1120)],
        )
        s2, accepted_old = apply_observation(s1, obs_old, params)
        self.assertFalse(accepted_old)
        self.assertEqual(s2.observed_ts, 2000)
        self.assertEqual(s2.actual_arr_ts[1], 1120)

    def test_feed_health_degraded_and_down(self) -> None:
        params = load_params()
        h = FeedHealth(feed_id="main")
        h = update_feed_health(h, 1000, True, 1000, params)
        self.assertEqual(h.status, "OK")
        h = update_feed_health(h, 1200, True, 1000, params)
        self.assertEqual(h.status, "DEGRADED")
        for t in (1260, 1320, 1380):
            h = update_feed_health(h, t, False, None, params)
        self.assertEqual(h.status, "DOWN")

    def test_risk_increases_with_delay_and_is_deterministic(self) -> None:
        params = load_params()
        j, l1_sched, l2_sched, st = _make_sample_setup()
        s2 = TrainState(train_key=l2_sched.train_key, observed_ts=1800, received_ts=1800, delay_sec=0, ref_seq=1)
        s1_ontime = TrainState(train_key=l1_sched.train_key, observed_ts=1800, received_ts=1800, delay_sec=0, ref_seq=1)
        s1_late = TrainState(train_key=l1_sched.train_key, observed_ts=1800, received_ts=1800, delay_sec=420, ref_seq=1)

        r_on_a = assess_risk(j, l1_sched, s1_ontime, l2_sched, s2, st, [], 1860, "OK", None, params)
        r_on_b = assess_risk(j, l1_sched, s1_ontime, l2_sched, s2, st, [], 1860, "OK", None, params)
        r_late = assess_risk(j, l1_sched, s1_late, l2_sched, s2, st, [], 1860, "OK", None, params)

        self.assertEqual(r_on_a.p_miss, r_on_b.p_miss)
        self.assertGreater(r_late.p_miss, r_on_a.p_miss)

    def test_policy_debounce_and_near_deadline(self) -> None:
        params = load_params()
        j, l1_sched, l2_sched, st = _make_sample_setup()
        s2 = TrainState(train_key=l2_sched.train_key, observed_ts=1800, received_ts=1800, delay_sec=0, ref_seq=1)
        s1 = TrainState(train_key=l1_sched.train_key, observed_ts=1800, received_ts=1800, delay_sec=360, ref_seq=1)
        r = assess_risk(j, l1_sched, s1, l2_sched, s2, st, [], 1860, "OK", None, params)

        # Force high risk with far tau -> first check should WATCH (debounced), second AT_RISK
        r.p_miss = 0.70
        r.tau_sec = 900.0
        d1 = apply_policy(j, r, params)
        self.assertIsNone(d1.notify_kind)
        self.assertEqual(d1.risk_streak, 1)

        j.risk_streak = d1.risk_streak
        j.alert_state = d1.next_state
        d2 = apply_policy(j, r, params)
        self.assertEqual(d2.notify_kind, "AT_RISK")
        self.assertEqual(d2.next_state, "AT_RISK")

        # Floor check on theta_alert
        self.assertGreaterEqual(theta_alert(100.0, None, params), params["policy"]["theta_alert_floor"])

    def test_schemas_and_handlers(self) -> None:
        s1 = json.loads((ROOT / "schemas" / "telemetry_ingested.schema.json").read_text(encoding="utf-8"))
        s2 = json.loads((ROOT / "schemas" / "connection_alert_decided.schema.json").read_text(encoding="utf-8"))
        self.assertIn("as_of_ts", s1["required"])
        self.assertIn("idempotency_key", s2["required"])

        errs = validate_journey_request({
            "user_id": "alice",
            "contact": {"type": "email", "value": "alice@example.com"},
            "service_date": "20251220",
            "transfer_profile": "STANDARD",
            "leg1": {"from_station_id": "NDLS", "to_station_id": "CNB", "sched_dep_local": "06:10"},
            "leg2": {"from_station_id": "CNB", "to_station_id": "LKO", "sched_dep_local": "11:40"},
        })
        self.assertEqual(errs, [])

        out = ingest_handler({"mode": "REPLAY", "as_of_ts": 1000, "fetch_ok": True, "observations": []}, None)
        self.assertEqual(out["feed_status"], "OK")


if __name__ == "__main__":
    unittest.main()
