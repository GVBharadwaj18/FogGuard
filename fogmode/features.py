"""Model inputs for one row (run, observed stop i, target stop j). design.md §5.2.

Phase 4. Every input must be known at `as_of` (the time the train passed stop i).
"""

FEATURES_V1 = [
    "delay_i", "is_origin_obs", "delay_trend", "stops_ahead", "dist_ahead_km", "sched_run_min",
    "sched_min_per_km", "j_is_final", "type_code", "hour_ist", "day_of_week", "holiday_window", "recent_delay_j",
]
WEATHER_FEATURES = ["temp_i", "rh_i", "wind_i", "precip_3h_i", "fog_hours_12h_i", "fog_j_now"]
FEATURES_V2 = FEATURES_V1 + WEATHER_FEATURES

# Candidate groups on top of V2 (design.md §5.3). Each is kept only if it passes the group gate in §6.3.
EXTRA_GROUPS = {
    "history": ["recent_delta_ij", "recent_delay_i"],
    "history_fresh": ["last3_delta_ij", "last3_delay_j"],
    "regime": ["corridor_change_24h", "corridor_delay_24h"],
    "run": ["max_delay_so_far", "origin_delay", "delay_trend_3", "n_missing_before"],
    "schedule": ["dwell_ahead_min", "j_sched_hour", "route_frac_i", "j_zone", "j_traffic"],
    "network": ["j_others_delay_2h", "j_others_change_2h", "j_others_n_2h", "path_others_change_2h", "path_others_n_2h"],
    "weather_path": ["fog_frac_path_now", "fog_hours_12h_j"],
}
# Leading candidate from the rolling-fold preview (design.md §6.5): V1 plus every group that helped, no weather.
# Phase 5 confirms or trims it with the gates in §6.3 before anything ships.
FEATURES_V3 = FEATURES_V1 + [f for g in ("history_fresh", "regime", "network", "schedule", "run")
                             for f in EXTRA_GROUPS[g]]
CATEGORICAL = ["type_code", "j_zone"]
FEATURES_ALL = FEATURES_V2 + [f for g in EXTRA_GROUPS.values() for f in g]

def build_features(run, sched, i, j, as_of, weather=None, holidays=None) -> dict:
    raise NotImplementedError("Phase 4")
