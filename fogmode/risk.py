"""Connection risk at CNB (design.md §7.1). Pure Python (runs in Lambda and in eval/backtest.py).

A = leg 1 arrival at CNB, D = leg 2 departure from CNB, T = the passenger's transfer time. Made when A + T <= D.
"""
from fogmode.quantiles import from_uniform, transfer_minutes, uniforms

HUB = "CNB"


def cnb_delay(reports, hub_sn, predict, prior):
    """Delay distribution at CNB for one train run.

    reports: {station_no: (delay, event_ts)} known at as_of. predict(i) -> (q10, q50, q90) of the change from stop i
    (shipped model, or B1 when out of range). prior: (q10, q50, q90) delay at CNB from training dates.
    Returns ("fixed", delay) or ("q", q10, q50, q90).
    """
    if hub_sn in reports:  # 1. reported at CNB
        return ("fixed", reports[hub_sn][0])
    later = [sn for sn in reports if sn > hub_sn]
    if later:  # 2. passed CNB without a report: the first later report's delay
        return ("fixed", reports[min(later)][0])
    earlier = [sn for sn in reports if sn < hub_sn]
    if earlier:  # 3. model: latest report before CNB + predicted change
        i = max(earlier)
        q = predict(i)
        d = reports[i][0]
        return ("q", d + q[0], d + q[1], d + q[2])
    return ("q",) + tuple(prior)  # 4. no report yet


def _delays(dist, us):
    return [dist[1]] * len(us) if dist[0] == "fixed" else from_uniform(dist[1], dist[2], dist[3], us)


def _not_before(times, dist, as_of):
    """A train with no report at (or past) CNB yet is not there yet: its time at CNB is no earlier than now."""
    return times if dist[0] == "fixed" else [max(t, as_of) for t in times]


def arrival_ts(leg, delays):
    """leg: {"sched_arr_ts"} at CNB. Arrival times for each delay sample."""
    return [leg["sched_arr_ts"] + d * 60 for d in delays]


def departure_ts(leg, delays, min_dwell_min):
    """leg: {"sched_dep_ts", "sched_arr_ts" (None if CNB is its origin)}. No early departures."""
    if leg["sched_arr_ts"] is None:  # CNB is the origin: the delay is a departure delay
        return [leg["sched_dep_ts"] + max(0.0, d) * 60 for d in delays]
    return [max(leg["sched_dep_ts"], leg["sched_arr_ts"] + (d + min_dwell_min) * 60) for d in delays]


MAX_ALTERNATIVES = 3  # plan B and up to 2 more: enough choice on the status page without a long list


def assess(leg1, leg2, dist1, dist2, profile, as_of, params, candidates=()):
    """p_miss, whether leg 2 has left, plan B, and the alternatives.

    alternatives: the first MAX_ALTERNATIVES later trains that are as reliable as plan B (p_make >= plan_b_min_p_make),
    by departure; plan B is the first of them, so its meaning (and the backtest's) is unchanged.

    candidates: [(leg, dist)] for later trains from CNB to the destination (already filtered to the date and window).
    """
    r, n = params["risk"], params["risk"]["mc_samples"]
    uA, uD, uT = uniforms(n, "A"), uniforms(n, "D"), uniforms(n, "T")
    A = _not_before(arrival_ts(leg1, _delays(dist1, uA)), dist1, as_of)
    D = _not_before(departure_ts(leg2, _delays(dist2, uD), r["min_dwell_min"]), dist2, as_of)
    T = [t * 60 for t in transfer_minutes(profile, uT, r["transfer"])]
    p_miss = sum(a + t > d for a, t, d in zip(A, T, D)) / n
    leg2_left = dist2[0] == "fixed" and as_of >= D[0]
    alternatives = []
    for leg, dist in sorted(candidates, key=lambda c: c[0]["sched_dep_ts"]):
        Dc = _not_before(departure_ts(leg, _delays(dist, uD), r["min_dwell_min"]), dist, as_of)
        if dist[0] == "fixed" and as_of >= Dc[0]:
            continue  # already gone
        p_make = sum(a + t <= d for a, t, d in zip(A, T, Dc)) / n
        if p_make >= params["policy"]["plan_b_min_p_make"]:
            alternatives.append({"train_no": leg["train_no"], "sched_dep_ts": leg["sched_dep_ts"], "p_make": p_make})
            if len(alternatives) == MAX_ALTERNATIVES:
                break
    plan_b = alternatives[0] if alternatives else None
    a_med = sorted(A)[n // 2]
    return {"p_miss": p_miss, "leg2_left": leg2_left, "plan_b": plan_b, "alternatives": alternatives, "leg1_eta_ts": a_med,
            "leg1_delay_q": dist1[1:] if dist1[0] == "q" else (dist1[1],) * 3}
