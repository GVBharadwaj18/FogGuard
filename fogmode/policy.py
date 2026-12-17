"""Alert threshold policy, debounce, hysteresis, cooldown, and Plan B replanning (§1.4)."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from fogmode.params import load_params
from fogmode.types import Journey, PolicyDecision, RiskAssessment


def theta_alert(tau_sec: float, wait_sec: float | None, params: dict[str, Any] | None = None) -> float:
    """Dynamic alert threshold θ_alert(τ, W) (§1.4)."""
    cfg = (params or load_params())["policy"]
    t_near = float(cfg["tau_near_sec"])
    t_far = float(cfg["tau_far_sec"])
    th_near = float(cfg["theta_alert_near"])
    th_far = float(cfg["theta_alert_far"])
    floor = float(cfg["theta_alert_floor"])
    discount = float(cfg["theta_consequence_discount"])
    long_wait = float(cfg["long_wait_sec"])

    frac = max(0.0, min(1.0, (tau_sec - t_near) / max(1.0, t_far - t_near)))
    base = th_near + (th_far - th_near) * frac
    cost_penalty = discount if (wait_sec is None or wait_sec >= long_wait) else 0.0
    return max(floor, base - cost_penalty)


def propose_level(assessment: RiskAssessment, params: dict[str, Any] | None = None) -> str:
    """Map RiskAssessment to proposed alert level: OK / WATCH / AT_RISK / MISSED."""
    cfg = (params or load_params())["policy"]
    if assessment.leg2_certain_missed or assessment.p_miss >= float(cfg["theta_missed"]):
        return "MISSED"
    if assessment.p_miss >= theta_alert(assessment.tau_sec, assessment.wait_sec, params):
        return "AT_RISK"
    if assessment.p_miss >= float(cfg["theta_clear"]):
        return "WATCH"
    return "OK"


def apply_policy(
    journey: Journey,
    assessment: RiskAssessment,
    params: dict[str, Any] | None = None,
) -> PolicyDecision:
    """Evaluate state machine transitions in strict §1.4 priority order."""
    p = params or load_params()
    cfg = p["policy"]
    as_of = assessment.as_of_ts
    proposed = propose_level(assessment, p)

    risk_streak = journey.risk_streak + 1 if proposed in ("AT_RISK", "MISSED") else 0
    missed_streak = journey.missed_streak + 1 if proposed == "MISSED" else 0
    ok_streak = journey.ok_streak + 1 if proposed == "OK" else 0

    debounce = int(cfg["debounce_evals"])
    cooled = journey.last_notified_ts == 0 or (as_of - journey.last_notified_ts) >= int(cfg["cooldown_sec"])

    # Rule 1: Expired (> 3h past the later of leg-2 scheduled departure and leg-1 estimated arrival;
    # Indian Railways trains run 3h+ late often enough that schedule time alone ends live journeys)
    leg1_est_arr = as_of + assessment.tau_sec
    if as_of > max(journey.leg2_sched_dep_ts, leg1_est_arr) + int(cfg["expire_after_sec"]):
        return PolicyDecision(
            proposed_level=proposed,
            next_state="ENDED",
            end_reason="EXPIRED",
            risk_streak=risk_streak,
            missed_streak=missed_streak,
            ok_streak=ok_streak,
        )

    # Rule 2: Leg 1 cancelled or skipping interchange
    if assessment.leg1_certain_cancelled:
        return PolicyDecision(
            proposed_level=proposed,
            next_state="ENDED",
            notify_kind="LEG1_CANCELLED",
            end_reason="LEG1_CANCELLED",
            risk_streak=risk_streak,
            missed_streak=missed_streak,
            ok_streak=ok_streak,
        )

    # Rule 3: Leg 2 departed and p_miss < 0.5 -> CONNECTED
    if assessment.leg2_departed and assessment.p_miss < 0.5:
        return PolicyDecision(
            proposed_level=proposed,
            next_state="ENDED",
            end_reason="CONNECTED",
            risk_streak=risk_streak,
            missed_streak=missed_streak,
            ok_streak=ok_streak,
        )

    # Rule 4: Certain MISSED or repeated near-certainty (no cooldown). Own count, not `debounce`,
    # so tuning debounce down to 1 never makes the irreversible replan single-shot.
    if assessment.leg2_certain_missed or missed_streak >= int(cfg["missed_confirm_evals"]):
        if assessment.backup is not None and journey.replan_count < int(cfg["max_replans"]):
            return PolicyDecision(
                proposed_level=proposed,
                next_state="OK",
                notify_kind="MISSED",
                replan_to=assessment.backup,
                risk_streak=0,
                missed_streak=0,
                ok_streak=0,
            )
        return PolicyDecision(
            proposed_level=proposed,
            next_state="ENDED",
            notify_kind="MISSED",
            end_reason="MISSED_NO_REPLAN",
            risk_streak=risk_streak,
            missed_streak=missed_streak,
            ok_streak=ok_streak,
        )

    # Rule 5 & 5': Currently OK or WATCH
    if journey.alert_state in ("OK", "WATCH"):
        near_deadline = assessment.tau_sec <= float(cfg["tau_near_sec"])
        if proposed in ("AT_RISK", "MISSED") and (risk_streak >= debounce or near_deadline) and cooled:
            return PolicyDecision(
                proposed_level=proposed,
                next_state="AT_RISK",
                notify_kind="AT_RISK",
                risk_streak=risk_streak,
                missed_streak=missed_streak,
                ok_streak=ok_streak,
            )
        nxt = "WATCH" if proposed in ("WATCH", "AT_RISK", "MISSED") else "OK"
        return PolicyDecision(
            proposed_level=proposed,
            next_state=nxt,
            risk_streak=risk_streak,
            missed_streak=missed_streak,
            ok_streak=ok_streak,
        )

    # Rule 6, 6', 6'': Currently AT_RISK
    if journey.alert_state == "AT_RISK":
        if ok_streak >= debounce and cooled:
            return PolicyDecision(
                proposed_level=proposed,
                next_state="OK",
                notify_kind="RECOVERED",
                risk_streak=risk_streak,
                missed_streak=missed_streak,
                ok_streak=ok_streak,
            )
        curr_backup = assessment.backup.train_key if assessment.backup else None
        if curr_backup != journey.last_notified_backup_train_key and cooled:
            return PolicyDecision(
                proposed_level=proposed,
                next_state="AT_RISK",
                notify_kind="BACKUP_CHANGED",
                risk_streak=risk_streak,
                missed_streak=missed_streak,
                ok_streak=ok_streak,
            )
        return PolicyDecision(
            proposed_level=proposed,
            next_state="AT_RISK",
            risk_streak=risk_streak,
            missed_streak=missed_streak,
            ok_streak=ok_streak,
        )

    return PolicyDecision(
        proposed_level=proposed,
        next_state=journey.alert_state,
        risk_streak=risk_streak,
        missed_streak=missed_streak,
        ok_streak=ok_streak,
    )


def advance_journey(journey: Journey, decision: PolicyDecision, assessment: RiskAssessment) -> Journey:
    """Journey after a decision is saved: the one state update EvaluateFn, replay and backtest share."""
    j = replace(
        journey,
        alert_state=decision.next_state,
        end_reason=decision.end_reason or journey.end_reason,
        risk_streak=decision.risk_streak,
        missed_streak=decision.missed_streak,
        ok_streak=decision.ok_streak,
        last_eval_ts=assessment.as_of_ts,
        version=journey.version + 1,
    )
    if decision.notify_kind is not None:
        j.notify_seq += 1
        j.last_notified_kind = decision.notify_kind
        j.last_notified_ts = assessment.as_of_ts
        j.last_notified_backup_train_key = assessment.backup.train_key if assessment.backup else None
    b = decision.replan_to
    if b is not None:
        j.leg2_train_key, j.leg2_board_seq, j.leg2_alight_seq = b.train_key, b.board_seq, b.alight_seq
        j.leg2_sched_dep_ts, j.leg2_sched_arr_ts = b.sched_dep_ts, b.sched_arr_ts
        j.replan_count += 1
        j.last_notified_backup_train_key = None  # old plan B is now leg 2; pick a fresh one
    return j
