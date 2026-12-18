"""Model inputs for one row (run, observed stop i, target stop j). design.md §5.2.

Phase 4. Every input must be known at `as_of` (the time the train passed stop i).
"""

FEATURES_V1 = [
    "delay_i", "is_origin_obs", "delay_trend", "stops_ahead", "dist_ahead_km", "sched_run_min",
    "sched_min_per_km", "j_is_final", "type_code", "hour_ist", "day_of_week", "holiday_window", "recent_delay_j",
]
WEATHER_FEATURES = ["temp_i", "rh_i", "wind_i", "precip_3h_i", "fog_hours_12h_i", "fog_j_now"]
FEATURES_V2 = FEATURES_V1 + WEATHER_FEATURES

def build_features(run, sched, i, j, as_of, weather=None, holidays=None) -> dict:
    raise NotImplementedError("Phase 4")
