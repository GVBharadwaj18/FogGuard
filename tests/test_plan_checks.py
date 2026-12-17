"""Checks that pin the code to docs/FINAL_PLAN.md: the §1.2 sanity table and the plan changes."""

from __future__ import annotations

import copy
import json
import unittest

from fogmode.params import load_params
from fogmode.policy import advance_journey, apply_policy
from fogmode.risk import assess_risk
from fogmode.state import apply_observation
from fogmode.types import (
    Journey,
    PlanBCandidate,
    StationMeta,
    StopObservation,
    StopSchedule,
    TrainObservation,
    TrainSchedule,
    TrainState,
)
from functions.journey_api.app import lambda_handler as journey_api

T0 = 100_000
# The original plan's generic split-normal defaults (no fitted corridor table).
PLAN_DEFAULT_BASELINE = {
    "sigma0_sec": 45, "k_run": 8.0, "k_age": 24.0, "early_ratio": 0.5,
    "min_delay_sec": -120, "prior_quantiles_sec": [-30, 0, 30, 120, 420],
}


def _setup(leg1_delay: int, age_min: int) -> tuple:
    """Plan §1.2 scenario: 6-min connection, leg 2 leaves on time, p90 transfer 4 min, 20 min to go."""
    l1 = TrainSchedule("L1", "d", "r", "h", [StopSchedule(1, "A", "A", None, T0, T0),
                                             StopSchedule(2, "X", "X", None, T0 + 1200, T0 + 1200)])
    l2 = TrainSchedule("L2", "d", "r", "h", [StopSchedule(1, "X", "X", None, T0 + 1560, T0 + 1560),
                                             StopSchedule(2, "D", "D", None, T0 + 5000, T0 + 5000)])
    st = StationMeta("X", "X", "Asia/Kolkata", 240.0)
    j = Journey("j_000000000000", "u_1", "d", "STANDARD", 0, "L1", 1, 2, T0 + 1200,
                "L2", 1, 2, T0 + 1560, T0 + 5000, "X", "D", 0)
    s1 = TrainState("L1", observed_ts=T0 - age_min * 60, received_ts=T0 - age_min * 60,
                    delay_sec=leg1_delay, ref_seq=1, obs_count=5)
    s2 = TrainState("L2", observed_ts=T0 - 60, received_ts=T0 - 60, delay_sec=0, ref_seq=1,
                    obs_count=5, actual_dep_ts={1: T0 + 1560})  # leg 2 leaves exactly on time
    return j, l1, s1, l2, s2, st


def _params_plan_defaults() -> dict:
    p = copy.deepcopy(load_params())
    p["delay_baseline"] = dict(PLAN_DEFAULT_BASELINE)
    return p


class PlanSanityTable(unittest.TestCase):
    def test_section_1_2_table_within_002(self) -> None:
        p = _params_plan_defaults()
        for delay, age, expected in [(0, 1, .11), (0, 10, .18), (0, 20, .22), (120, 1, .36),
                                     (180, 1, .55), (180, 10, .55), (300, 1, .94), (300, 10, .88)]:
            j, l1, s1, l2, s2, st = _setup(delay, age)
            r = assess_risk(j, l1, s1, l2, s2, st, [], T0, "OK", None, p)
            self.assertAlmostEqual(r.p_miss, expected, delta=0.02, msg=f"delay={delay} age={age}")


class PlanChanges(unittest.TestCase):
    def _risk(self, p_miss: float, tau: float, backup: PlanBCandidate | None = None):
        j, l1, s1, l2, s2, st = _setup(180, 1)
        r = assess_risk(j, l1, s1, l2, s2, st, [], T0, "OK", None, _params_plan_defaults())
        r.p_miss, r.tau_sec, r.backup, r.leg2_departed, r.leg2_certain_missed = p_miss, tau, backup, False, False
        return j, r

    def test_advance_journey_remembers_notified_backup(self) -> None:
        """Without saving the notified plan B, BACKUP_CHANGED would re-fire after every cooldown."""
        b = PlanBCandidate("PB", 1, 2, T0 + 3600, T0 + 7000, T0 + 3600, T0 + 7000, 0.9)
        j, r = self._risk(0.7, 100.0, backup=b)  # tau <= 5 min -> alerts without debounce
        d = apply_policy(j, r)
        self.assertEqual(d.notify_kind, "AT_RISK")
        j = advance_journey(j, d, r)
        self.assertEqual((j.alert_state, j.notify_seq, j.last_notified_backup_train_key), ("AT_RISK", 1, "PB"))
        r.as_of_ts += 600  # well past cooldown, same plan B
        self.assertIsNone(apply_policy(j, r).notify_kind)

    def test_missed_needs_two_checks_even_with_debounce_1(self) -> None:
        p = copy.deepcopy(load_params())
        p["policy"]["debounce_evals"] = 1
        j, r = self._risk(0.97, 600.0)
        d = apply_policy(j, r, p)
        self.assertNotEqual(d.notify_kind, "MISSED")
        j = advance_journey(j, d, r)
        self.assertEqual(apply_policy(j, r, p).notify_kind, "MISSED")

    def test_replan_rewrites_leg2(self) -> None:
        b = PlanBCandidate("PB", 3, 7, T0 + 3600, T0 + 7000, T0 + 3600, T0 + 7000, 0.9)
        j, r = self._risk(0.97, 600.0, backup=b)
        j = advance_journey(j, apply_policy(j, r), r)
        d = apply_policy(j, r)
        self.assertEqual(d.notify_kind, "MISSED")
        j = advance_journey(j, d, r)
        self.assertEqual((j.leg2_train_key, j.leg2_board_seq, j.replan_count, j.alert_state), ("PB", 3, 1, "OK"))
        self.assertEqual((j.risk_streak, j.missed_streak, j.last_notified_backup_train_key), (0, 0, None))

    def test_no_expiry_while_leg1_is_hours_late(self) -> None:
        j, r = self._risk(0.1, 0.0)
        r.as_of_ts = j.leg2_sched_dep_ts + 4 * 3600  # 4h past leg-2 schedule, leg 1 still arriving
        r.tau_sec = 1800.0
        self.assertNotEqual(apply_policy(j, r).end_reason, "EXPIRED")
        r.tau_sec = -4 * 3600.0  # leg 1 arrived long ago
        self.assertEqual(apply_policy(j, r).end_reason, "EXPIRED")

    def test_late_backlog_actual_marks_stop_passed(self) -> None:
        s = TrainState("T", observed_ts=2000, received_ts=2000)
        old = TrainObservation("T", 1500, 2100, stops=[StopObservation(seq=4, arr_actual_ts=1400)])
        s2, accepted = apply_observation(s, old)
        self.assertFalse(accepted)
        self.assertEqual(s2.last_passed_seq, 4)

    def test_fitted_baseline_is_wider_than_plan_default(self) -> None:
        """Indian Railways delays grow by tens of minutes; the fitted table must reflect that."""
        from fogmode.distributions import baseline_quantiles
        fitted = baseline_quantiles(0.0, 3600.0, 60.0, True, load_params())
        generic = baseline_quantiles(0.0, 3600.0, 60.0, True, _params_plan_defaults())
        self.assertGreater(fitted[4] - fitted[0], 3 * (generic[4] - generic[0]))
        self.assertEqual(fitted, sorted(fitted))

    def test_journey_api_rejects_bad_json(self) -> None:
        ev = {"requestContext": {"http": {"method": "POST"}}, "body": "{not json"}
        self.assertEqual(journey_api(ev, None)["statusCode"], 400)
        ev["body"] = json.dumps(["a", "list"])
        self.assertEqual(journey_api(ev, None)["statusCode"], 400)


if __name__ == "__main__":
    unittest.main()
