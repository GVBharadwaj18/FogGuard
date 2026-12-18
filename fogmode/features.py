"""Model inputs for one row (run, last reported stop i, target stop j, prediction time as_of). design.md §5.2.

`build_features` is the serving version used by the app. pipeline/build_rows.py computes the same inputs in bulk for
training; tests/test_features.py checks that both give identical values. Pure Python: no pandas/numpy (runs in Lambda).
"""
import datetime as dt

FEATURES_V1 = [
    "delay_i", "is_origin_obs", "delay_trend", "stops_ahead", "dist_ahead_km", "sched_run_min", "sched_min_per_km",
    "j_is_final", "type_code", "hour_ist", "day_of_week", "holiday_window", "recent_delay_j",
    "mins_since_report", "overdue_min", "network_delay_60m", "sched_load_j",
]
WEATHER_FEATURES = ["vis_i", "fog_hours_12h_i", "min_vis_ahead", "temp_i", "rh_i", "wind_i", "precip_3h_i"]
FEATURES_V2 = FEATURES_V1 + WEATHER_FEATURES
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def build_features(train, run, i, j, as_of, network_delay, weather):
    """Inputs for predicting the delay change from stop i (the run's latest report at as_of) to stop j.

    train: {"type_code", "last_station_no", "stops": {station_no: {"dist_km", "sched_min", "cell_id"}}} (window stops)
    run:   {"midnight_ts", "holiday_window", "reports": {station_no: (delay, event_ts)},
            "recent_delay": {station_no: value or None}, "sched_load": {station_no: n}}
    network_delay: mean delay of other runs' reports in (as_of - 60 min, as_of], or None (computed by the caller)
    weather: function (cell_id, hour_ts) -> {"vis_m", "fog_hours_12h", "temp_c", "rh_pct", "wind_kmh", "precip_3h"}
    """
    stops, reps = train["stops"], run["reports"]
    delay_i, event_i = reps[i]
    earlier = [sn for sn in reps if sn < i]
    window = sorted(stops)
    nxt = window[window.index(i) + 1]
    next_sched_ts = run["midnight_ts"] + round(stops[nxt]["sched_min"] * 60)
    dist = stops[j]["dist_km"] - stops[i]["dist_km"]
    run_min = stops[j]["sched_min"] - stops[i]["sched_min"]
    local = dt.datetime.fromtimestamp(as_of, IST)
    hour_ts = as_of // 3600 * 3600
    wi = weather(stops[i]["cell_id"], hour_ts)
    f = {
        "delay_i": delay_i,
        "is_origin_obs": int(i == 1),
        "delay_trend": delay_i - reps[max(earlier)][0] if earlier else None,
        "stops_ahead": j - i,
        "dist_ahead_km": dist,
        "sched_run_min": run_min,
        "sched_min_per_km": run_min / max(dist, 1),
        "j_is_final": int(j == train["last_station_no"]),
        "type_code": train["type_code"],
        "hour_ist": local.hour,
        "day_of_week": local.weekday(),
        "holiday_window": run["holiday_window"],
        "recent_delay_j": run["recent_delay"].get(j),
        "mins_since_report": (as_of - event_i) / 60,
        "overdue_min": max(0.0, as_of - (next_sched_ts + delay_i * 60)) / 60,
        "network_delay_60m": network_delay,
        "sched_load_j": run["sched_load"][j],
        "vis_i": wi["vis_m"],
        "fog_hours_12h_i": wi["fog_hours_12h"],
        "min_vis_ahead": min(weather(stops[sn]["cell_id"], hour_ts)["vis_m"] for sn in window if i < sn <= j),
        "temp_i": wi["temp_c"],
        "rh_i": wi["rh_pct"],
        "wind_i": wi["wind_kmh"],
        "precip_3h_i": wi["precip_3h"],
    }
    return f
