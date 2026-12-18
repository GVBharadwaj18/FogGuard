"""Alert policy: OK / AT_RISK / ENDED and the emails AT_RISK, RECOVERED, MISSED (design.md §7.2). Pure Python."""


def new_state():
    return {"state": "OK", "risk_streak": 0, "clear_streak": 0, "missed_streak": 0, "last_notified_ts": None,
            "end_reason": None}


def apply_policy(st, assessment, as_of, leg2_sched_dep_ts, params):
    """Returns (new_state, email kind or None). One call per tick; `st` is not modified."""
    p, pol = assessment["p_miss"], params["policy"]
    s = dict(st)
    if s["state"] == "ENDED":
        return s, None
    s["risk_streak"] = s["risk_streak"] + 1 if p >= pol["theta_alert"] else 0
    s["clear_streak"] = s["clear_streak"] + 1 if p < pol["theta_clear"] else 0
    s["missed_streak"] = s["missed_streak"] + 1 if p >= pol["theta_missed"] else 0
    cooled = s["last_notified_ts"] is None or as_of - s["last_notified_ts"] >= pol["cooldown_min"] * 60
    k = pol["debounce_ticks"]

    def end(reason, kind=None):
        s.update(state="ENDED", end_reason=reason)
        if kind:
            s["last_notified_ts"] = as_of
        return s, kind

    if as_of > leg2_sched_dep_ts + pol["expire_after_h"] * 3600:  # 1
        return end("EXPIRED")
    if assessment["leg2_left"] and p < 0.5:  # 2
        return end("CONNECTED")
    if (assessment["leg2_left"] and p >= 0.5) or s["missed_streak"] >= k:  # 3: no cooldown
        return end("MISSED", "MISSED")
    if s["state"] == "OK" and s["risk_streak"] >= k and cooled:  # 4
        s.update(state="AT_RISK", last_notified_ts=as_of)
        return s, "AT_RISK"
    if s["state"] == "AT_RISK" and s["clear_streak"] >= k and cooled:  # 5
        s.update(state="OK", last_notified_ts=as_of)
        return s, "RECOVERED"
    return s, None  # 6
