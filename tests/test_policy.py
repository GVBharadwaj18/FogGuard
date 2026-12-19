"""Phase 6. Risk and alert policy cases (design.md §7.1, §7.2, §9 Phase 6)."""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from fogmode.policy import apply_policy, new_state  # noqa: E402
from fogmode.risk import assess, cnb_delay  # noqa: E402

PARAMS = json.loads((ROOT / "config" / "params.json").read_text())
T0 = 1_768_000_000
LEG1 = {"train_no": "11111", "sched_arr_ts": T0}
LEG2 = {"train_no": "22222", "sched_arr_ts": T0 + 20 * 60, "sched_dep_ts": T0 + 30 * 60}  # 30 min scheduled slack


def p(delay1, as_of=T0 - 3600, dist2=("q", 0, 5, 20)):
    return assess(LEG1, LEG2, ("q", delay1, delay1 + 5, delay1 + 20), dist2, "STANDARD", as_of, PARAMS)


def tick(st, p_miss, as_of, leg2_left=False):
    return apply_policy(st, {"p_miss": p_miss, "leg2_left": leg2_left}, as_of, LEG2["sched_dep_ts"], PARAMS)


def test_p_miss_rises_with_leg1_delay_and_is_deterministic():
    ps = [p(d)["p_miss"] for d in (0, 15, 30, 60)]
    assert ps == sorted(ps) and ps[0] < 0.2 and ps[-1] > 0.9
    assert p(15) == p(15)


def test_leg2_gone_and_leg1_not_at_cnb_is_a_certain_miss():
    as_of = LEG2["sched_dep_ts"] + 600
    r = assess(LEG1, LEG2, ("q", 0, 5, 20), ("fixed", 0), "STANDARD", as_of, PARAMS)
    assert r["leg2_left"] and r["p_miss"] == 1.0
    st, kind = tick(new_state(), r["p_miss"], as_of, leg2_left=True)
    assert kind == "MISSED" and st["state"] == "ENDED"


def test_cnb_delay_cases():
    pred = lambda i: (0, 5, 10)
    assert cnb_delay({3: (20, 1)}, 3, pred, (0, 0, 0)) == ("fixed", 20)          # reported at CNB
    assert cnb_delay({2: (5, 1), 4: (30, 2)}, 3, pred, (0, 0, 0)) == ("fixed", 30)  # passed CNB unreported
    assert cnb_delay({2: (5, 1)}, 3, pred, (0, 0, 0)) == ("q", 5, 10, 15)          # model from the last report
    assert cnb_delay({}, 3, pred, (1, 2, 3)) == ("q", 1, 2, 3)                     # prior


def test_single_bad_tick_sends_nothing():
    st, kind = tick(new_state(), 0.9, T0 - 3600)
    assert kind is None
    st, kind = tick(st, 0.1, T0 - 3300)
    assert kind is None and st["state"] == "OK"


def test_at_risk_needs_two_ticks_then_recovered_needs_two_calm_ticks_and_cooldown():
    st, k1 = tick(new_state(), 0.7, T0 - 7200)
    st, k2 = tick(st, 0.7, T0 - 6900)
    assert (k1, k2) == (None, "AT_RISK")
    st, k3 = tick(st, 0.1, T0 - 6600)
    st, k4 = tick(st, 0.1, T0 - 6300)  # 2 calm ticks but only 10 min after AT_RISK: cooldown is 30 min
    assert (k3, k4) == (None, None) and st["state"] == "AT_RISK"
    for t in (T0 - 6000, T0 - 5700, T0 - 5400):  # still inside the 30-min cooldown
        st, k = tick(st, 0.1, t)
        assert k is None
    for t in (T0 - 5100,):  # cooldown over
        st, k = tick(st, 0.1, t)
    assert k == "RECOVERED" and st["state"] == "OK"


def test_probable_miss_needs_two_ticks_above_095():
    st, k1 = tick(new_state(), 0.97, T0 - 600)
    st, k2 = tick(st, 0.97, T0 - 300)
    assert (k1, k2) == (None, "MISSED") and st["end_reason"] == "MISSED"


def test_connected_and_expired_end_quietly():
    st, k = tick(new_state(), 0.1, LEG2["sched_dep_ts"] + 60, leg2_left=True)
    assert (k, st["end_reason"]) == (None, "CONNECTED")
    st, k = tick(new_state(), 0.6, LEG2["sched_dep_ts"] + 7 * 3600)
    assert (k, st["end_reason"]) == (None, "EXPIRED")


def test_plan_b_is_the_earliest_catchable_train():
    later = [({"train_no": "33333", "sched_arr_ts": None, "sched_dep_ts": T0 + 40 * 60}, ("q", 0, 10, 60)),
             ({"train_no": "44444", "sched_arr_ts": None, "sched_dep_ts": T0 + 120 * 60}, ("q", 0, 5, 20))]
    r = assess(LEG1, LEG2, ("q", 30, 45, 80), ("q", 0, 5, 20), "STANDARD", T0 - 3600, PARAMS, later)
    assert r["plan_b"]["train_no"] == "44444" and r["plan_b"]["p_make"] >= 0.8
    assert [a["train_no"] for a in r["alternatives"]] == ["44444"]  # 33333 is too risky to offer


def test_alternatives_are_the_first_three_reliable_trains():
    later = [({"train_no": str(n), "sched_arr_ts": None, "sched_dep_ts": T0 + h * 3600}, ("q", 0, 5, 20))
             for n, h in [(55555, 5), (33333, 2), (44444, 3), (66666, 4)]]
    r = assess(LEG1, LEG2, ("q", 30, 45, 80), ("q", 0, 5, 20), "STANDARD", T0 - 3600, PARAMS, later)
    assert [a["train_no"] for a in r["alternatives"]] == ["33333", "44444", "66666"] and r["plan_b"] == r["alternatives"][0]
