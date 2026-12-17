"""Build enriched Indian Railways + Open-Meteo weather datasets for Fog Mode & FogGuard AI.

Sources combined:
1. pjay-in/indian-railways-delays (Hugging Face): real daily train-stop schedules & delays (Nov 2025 - Feb 2026)
2. KoyenaChowdhury/RSTGCN (GitHub): Indian Railway Network edge distances & station-zone mappings
3. Open-Meteo Historical Forecast API: hourly visibility, fog WMO codes, dew point, humidity, wind, pressure
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import io
import json
import math
import os
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config" / "corridor.json"
RAW_DIR = ROOT / "data" / "raw"
PJAY_DIR = RAW_DIR / "pjay_daily"
RSTGCN_DIR = RAW_DIR / "rstgcn"
PROC_DIR = ROOT / "data" / "processed"

IST = timezone(timedelta(hours=5, minutes=30))
PJAY_BASE = "https://huggingface.co/datasets/pjay-in/indian-railways-delays/resolve/main/2025-02-08_2026-02-07"
RSTGCN_ZIP_URL = "https://github.com/KoyenaChowdhury/RSTGCN/raw/main/Indian-Railway-Network-and-Delays.zip"
OPEN_METEO_URL = "https://historical-forecast-api.open-meteo.com/v1/forecast"


def load_config() -> dict[str, Any]:
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def ensure_rstgcn() -> tuple[pd.DataFrame, dict[str, str]]:
    RSTGCN_DIR.mkdir(parents=True, exist_ok=True)
    edges_path = RSTGCN_DIR / "IRN_edges.csv"
    zones_path = RSTGCN_DIR / "stations_zones_mapping.json"
    if not (edges_path.exists() and zones_path.exists()):
        zip_path = RSTGCN_DIR / "Indian-Railway-Network-and-Delays.zip"
        if not zip_path.exists():
            print("Downloading RSTGCN network topology...")
            r = requests.get(RSTGCN_ZIP_URL, timeout=90)
            r.raise_for_status()
            zip_path.write_bytes(r.content)
        with zipfile.ZipFile(zip_path) as zf:
            for member, out_path in [
                ("Indian-Railway-Network-and-Delays/IRN_edges.csv", edges_path),
                ("Indian-Railway-Network-and-Delays/stations_zones_mapping.json", zones_path),
            ]:
                out_path.write_bytes(zf.read(member))
    edges = pd.read_csv(edges_path)
    with open(zones_path, "r", encoding="utf-8") as f:
        zones = json.load(f)
    return edges, zones


def fetch_weather_for_corridor(cfg: dict[str, Any]) -> pd.DataFrame:
    cache_pq = RAW_DIR / "weather_16_stations_hourly.parquet"
    cache_csv = RAW_DIR / "weather_16_stations_hourly.csv"
    if cache_pq.exists():
        print(f"Using cached weather: {cache_pq}")
        return pd.read_parquet(cache_pq)

    start_dt = (pd.Timestamp(cfg["date_range"]["start_date"]) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    end_dt = (pd.Timestamp(cfg["date_range"]["end_date"]) + pd.Timedelta(days=2)).strftime("%Y-%m-%d")
    hourly_vars = (
        "temperature_2m,relative_humidity_2m,dew_point_2m,apparent_temperature,"
        "precipitation,rain,weather_code,pressure_msl,cloud_cover,"
        "wind_speed_10m,wind_gusts_10m,wind_direction_10m,visibility"
    )

    frames: list[pd.DataFrame] = []
    for st in cfg["stations"]:
        print(f"Fetching Open-Meteo hourly weather for {st['station_id']} ({st['name']})...")
        r = requests.get(
            OPEN_METEO_URL,
            params={
                "latitude": st["lat"],
                "longitude": st["lon"],
                "start_date": start_dt,
                "end_date": end_dt,
                "hourly": hourly_vars,
                "timezone": cfg["timezone"],
            },
            timeout=30,
        )
        r.raise_for_status()
        hourly = r.json()["hourly"]
        df_s = pd.DataFrame(hourly)
        df_s["station_code"] = st["station_id"]
        df_s["time_ist"] = pd.to_datetime(df_s["time"]).dt.tz_localize(cfg["timezone"])
        df_s["hour_ts"] = df_s["time_ist"].astype("int64") // 10**9
        df_s["dew_point_spread_c"] = df_s["temperature_2m"] - df_s["dew_point_2m"]
        df_s["is_fog_wmo"] = df_s["weather_code"].isin([45, 48]).astype(int)
        # IMD fog scale: 0 clear (>1000m), 1 shallow/mist (500-1000m), 2 moderate (200-500m), 3 dense (50-200m), 4 very dense (<50m)
        vis = df_s["visibility"].fillna(10000.0)
        df_s["fog_severity"] = np.select(
            [vis < 50, vis < 200, vis < 500, vis < 1000],
            [4, 3, 2, 1],
            default=0,
        ).astype(int)
        df_s["fog_persistence_3h"] = (
            (vis < 500).astype(int).rolling(3, min_periods=1).sum().astype(int)
        )
        frames.append(df_s)

    weather = pd.concat(frames, ignore_index=True)
    weather.to_parquet(cache_pq, index=False)
    weather.to_csv(cache_csv, index=False)
    return weather


def _download_one_day(day: pd.Timestamp) -> Path | None:
    ym = day.strftime("%Y/%m")
    fname = day.strftime("%Y-%m-%d.parquet")
    out_path = PJAY_DIR / fname
    if out_path.exists() and out_path.stat().st_size > 1000:
        return out_path
    url = f"{PJAY_BASE}/{ym}/{fname}"
    r = requests.get(url, timeout=45)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    out_path.write_bytes(r.content)
    return out_path


def download_pjay_days(start_date: str, end_date: str) -> list[Path]:
    PJAY_DIR.mkdir(parents=True, exist_ok=True)
    days = pd.date_range(start_date, end_date, freq="D")
    print(f"Downloading/verifying {len(days)} daily parquet files from pjay-in/indian-railways-delays...")
    paths: list[Path] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        for res in ex.map(_download_one_day, days):
            if res is not None:
                paths.append(res)
    print(f"Available daily files: {len(paths)}")
    return sorted(paths)


def _to_unix_sec(s: pd.Series) -> pd.Series:
    """Convert any pandas datetime series ([s]/[ms]/[us]/[ns]) to float64 unix seconds (NaN for NaT)."""
    dt = pd.to_datetime(s, utc=True)
    out = np.full(len(dt), np.nan, dtype="float64")
    mask = dt.notna().to_numpy()
    if mask.any():
        out[mask] = dt.iloc[mask].dt.as_unit("ns").astype("int64").to_numpy() // 10**9
    return pd.Series(out, index=s.index)


def _ist_hour_ts(ts_series: pd.Series) -> pd.Series:
    """Floor unix seconds to the start of the IST (+05:30) hour."""
    return ((ts_series + 19800) // 3600) * 3600 - 19800


def _deterministic_platform(train_number: str, station_code: str, n_platforms: int) -> int:
    digest = hashlib.sha256(f"{train_number}|{station_code}".encode("utf-8")).hexdigest()
    return (int(digest[:8], 16) % max(1, n_platforms)) + 1


def _build_edge_lookup(edges: pd.DataFrame) -> tuple[dict[tuple[str, str], float], dict[str, int], dict[str, int]]:
    dist_map: dict[tuple[str, str], float] = {}
    degree_map: dict[str, int] = {}
    ntrains_map: dict[str, int] = {}
    for row in edges.itertuples(index=False):
        u, v, d, n = str(row[0]), str(row[1]), float(row[2]), int(row[3])
        dist_map[(u, v)] = d
        dist_map.setdefault((v, u), d)
        degree_map[u] = degree_map.get(u, 0) + 1
        ntrains_map[u] = ntrains_map.get(u, 0) + n
    return dist_map, degree_map, ntrains_map


def build_corridor_tables(
    cfg: dict[str, Any],
    day_paths: list[Path],
    weather: pd.DataFrame,
    edges: pd.DataFrame,
    zones: dict[str, str],
) -> tuple[pd.DataFrame, pd.DataFrame]:
    station_meta = {s["station_id"]: s for s in cfg["stations"]}
    station_set = set(station_meta.keys())
    dist_map, degree_map, ntrains_map = _build_edge_lookup(edges)

    corridor_rows: list[pd.DataFrame] = []
    for p in day_paths:
        df = pd.read_parquet(p)
        df["station_code"] = df["station_code"].astype(str)
        df["train_number"] = df["train_number"].astype(str)
        df["category"] = df["category"].astype(str).replace({"": "UNK"})
        df["start_date"] = df["start_date"].astype(str)
        df["train_key"] = df["train_number"] + "_" + df["start_date"]

        # Keep train runs that visit >= 2 of our 16 selected corridor stations
        hits = df[df["station_code"].isin(station_set)].groupby("train_key")["station_code"].nunique()
        valid_keys = hits[hits >= 2].index
        if len(valid_keys) == 0:
            continue

        sub_all = df[df["train_key"].isin(valid_keys)].sort_values(["train_key", "seq"]).copy()
        # Compute upstream trajectory metrics BEFORE filtering to the 16 stations
        sub_all["obs_delay_min"] = sub_all["arrival_delay_min"].fillna(sub_all["departure_delay_min"])
        sub_all["prev_any_station_code"] = sub_all.groupby("train_key")["station_code"].shift(1)
        sub_all["prev_any_delay_min"] = sub_all.groupby("train_key")["obs_delay_min"].shift(1)
        sub_all["total_route_stops"] = sub_all.groupby("train_key")["seq"].transform("count")

        # Causal rolling/expanding upstream delay stats (excluding current stop)
        sub_all["_shifted_delay"] = sub_all.groupby("train_key")["obs_delay_min"].shift(1)
        sub_all["upstream_mean_delay_min"] = (
            sub_all.groupby("train_key")["_shifted_delay"]
            .expanding(min_periods=1)
            .mean()
            .reset_index(level=0, drop=True)
        )
        sub_all["upstream_max_delay_min"] = (
            sub_all.groupby("train_key")["_shifted_delay"]
            .expanding(min_periods=1)
            .max()
            .reset_index(level=0, drop=True)
        )
        sub_all = sub_all.drop(columns=["_shifted_delay"])
        origin_delay = sub_all.groupby("train_key")["obs_delay_min"].transform("first")
        sub_all["origin_delay_min"] = origin_delay

        # Now filter to the 16 corridor stations
        corr = sub_all[sub_all["station_code"].isin(station_set)].copy()
        corr["prev_corridor_station_code"] = corr.groupby("train_key")["station_code"].shift(1)
        corr["prev_corridor_delay_min"] = corr.groupby("train_key")["obs_delay_min"].shift(1)
        corr["prev_corridor_sched_arr"] = corr.groupby("train_key")["scheduled_arrival"].shift(1)
        corr["prev_corridor_sched_dep"] = corr.groupby("train_key")["scheduled_departure"].shift(1)
        corr["corridor_stop_order"] = corr.groupby("train_key").cumcount() + 1
        corridor_rows.append(corr)

    full = pd.concat(corridor_rows, ignore_index=True)
    # Deduplicate if a train_key appears across adjacent daily files
    full = full.sort_values(["train_key", "seq"]).drop_duplicates(subset=["train_key", "seq"], keep="last").reset_index(drop=True)

    # Scheduled reference time (arrival for intermediate/end, departure for origin)
    full["sched_ref"] = full["scheduled_arrival"].fillna(full["scheduled_departure"])
    full["actual_ref"] = full["actual_arrival"].fillna(full["actual_departure"])
    full = full.dropna(subset=["sched_ref", "obs_delay_min"]).copy()

    # Scheduled & actual timestamps (unix sec, safe for [ms] resolution)
    sched_arr_u = _to_unix_sec(full["scheduled_arrival"])
    sched_dep_u = _to_unix_sec(full["scheduled_departure"])
    actual_arr_u = _to_unix_sec(full["actual_arrival"])
    actual_dep_u = _to_unix_sec(full["actual_departure"])

    full["sched_arr_ts"] = sched_arr_u.fillna(sched_dep_u).astype("int64")
    full["sched_dep_ts"] = sched_dep_u.fillna(sched_arr_u).astype("int64")
    full["actual_arr_ts"] = actual_arr_u.fillna(actual_dep_u).astype("int64")
    # Derive actual_dep_ts where NaT using scheduled halt (and no early departures!)
    sched_halt_sec = np.maximum(0, full["sched_dep_ts"] - full["sched_arr_ts"])
    min_halt_sec = np.where(sched_halt_sec >= 120, np.maximum(120, sched_halt_sec - 60), sched_halt_sec)
    derived_dep_ts = np.maximum(full["sched_dep_ts"], full["actual_arr_ts"] + min_halt_sec)
    raw_dep_ts = np.where(actual_dep_u.notna(), actual_dep_u, derived_dep_ts)
    full["actual_dep_ts"] = np.maximum(full["sched_dep_ts"], raw_dep_ts).astype("int64")
    full["arrival_delay_min"] = full["obs_delay_min"].astype(float)
    full["departure_delay_min"] = ((full["actual_dep_ts"] - full["sched_dep_ts"]) / 60.0).round(2)
    full["scheduled_halt_min"] = (sched_halt_sec / 60.0).round(1)

    # Time & calendar features
    sched_ist = pd.to_datetime(full["sched_arr_ts"], unit="s", utc=True).dt.tz_convert(cfg["timezone"])
    full["service_date"] = sched_ist.dt.strftime("%Y-%m-%d")
    full["hour_local"] = sched_ist.dt.hour.astype(int)
    full["day_of_week"] = sched_ist.dt.dayofweek.astype(int)
    full["is_weekend"] = (full["day_of_week"] >= 5).astype(int)
    full["is_night_fog_window"] = ((full["hour_local"] >= 22) | (full["hour_local"] <= 9)).astype(int)
    full["month"] = sched_ist.dt.month.astype(int)
    full["is_peak_fog_month"] = full["month"].isin([12, 1]).astype(int)

    # Station metadata & RSTGCN network attributes
    full["station_name"] = full["station_code"].map(lambda c: station_meta[c]["name"])
    full["station_zone"] = full["station_code"].map(lambda c: zones.get(c, station_meta[c]["zone"]))
    full["station_lat"] = full["station_code"].map(lambda c: station_meta[c]["lat"])
    full["station_lon"] = full["station_code"].map(lambda c: station_meta[c]["lon"])
    full["station_platforms"] = full["station_code"].map(lambda c: station_meta[c]["platforms"])
    full["is_interchange"] = full["station_code"].map(lambda c: int(station_meta[c]["is_interchange"]))
    full["platform"] = [
        _deterministic_platform(tn, sc, station_meta[sc]["platforms"])
        for tn, sc in zip(full["train_number"], full["station_code"])
    ]
    full["station_degree"] = full["station_code"].map(lambda c: degree_map.get(c, 0))
    full["station_ntrains"] = full["station_code"].map(lambda c: ntrains_map.get(c, 0))

    # Distance from previous stop (RSTGCN IRN_edges + Haversine fallback)
    def _edge_dist(u: Any, v: str) -> float:
        if not isinstance(u, str) or not u:
            return 0.0
        if (u, v) in dist_map:
            return dist_map[(u, v)]
        if u in station_meta and v in station_meta:
            lat1, lon1 = math.radians(station_meta[u]["lat"]), math.radians(station_meta[u]["lon"])
            lat2, lon2 = math.radians(station_meta[v]["lat"]), math.radians(station_meta[v]["lon"])
            dlat, dlon = lat2 - lat1, lon2 - lon1
            a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
            return round(6371.0 * 2 * math.asin(math.sqrt(a)) * 1.15, 1)
        return np.nan

    full["dist_from_prev_any_km"] = [
        _edge_dist(u, v) for u, v in zip(full["prev_any_station_code"], full["station_code"])
    ]
    full["dist_from_prev_corridor_km"] = [
        _edge_dist(u, v) for u, v in zip(full["prev_corridor_station_code"], full["station_code"])
    ]
    full["delay_delta_prev_any_min"] = (full["arrival_delay_min"] - full["prev_any_delay_min"]).round(2)
    full["delay_delta_prev_corridor_min"] = (full["arrival_delay_min"] - full["prev_corridor_delay_min"]).round(2)
    prev_corr_dep_u = _to_unix_sec(full["prev_corridor_sched_dep"]).fillna(
        _to_unix_sec(full["prev_corridor_sched_arr"])
    )
    full["sched_run_from_prev_corridor_min"] = ((full["sched_arr_ts"] - prev_corr_dep_u) / 60.0).round(1)

    # Causal station congestion in the preceding 90 minutes (only trains that ALREADY arrived before sched_arr_ts)
    full = full.sort_values(["station_code", "sched_arr_ts"]).reset_index(drop=True)
    congestion = np.zeros(len(full), dtype=float)
    for sc, grp in full.groupby("station_code", sort=False):
        idx = grp.index.to_numpy()
        s_ts = grp["sched_arr_ts"].to_numpy()
        a_ts = grp["actual_arr_ts"].to_numpy()
        d_min = grp["arrival_delay_min"].to_numpy()
        for k in range(len(idx)):
            t_now = s_ts[k]
            mask = (a_ts < t_now) & (a_ts >= t_now - 5400)
            if mask.any():
                congestion[idx[k]] = float(np.mean(d_min[mask]))
            else:
                congestion[idx[k]] = np.nan
    full["station_recent_congestion_90m_min"] = np.round(congestion, 2)

    # Merge hourly weather at scheduled arrival hour (aligned to IST +05:30 hours)
    full["hour_ts"] = _ist_hour_ts(full["sched_arr_ts"])
    w_cols = [
        "station_code", "hour_ts", "temperature_2m", "dew_point_2m", "dew_point_spread_c",
        "relative_humidity_2m", "apparent_temperature", "visibility", "fog_severity",
        "is_fog_wmo", "fog_persistence_3h", "weather_code", "wind_speed_10m",
        "wind_gusts_10m", "wind_direction_10m", "cloud_cover", "precipitation", "pressure_msl",
    ]
    w_sub = weather[w_cols].rename(columns={
        "temperature_2m": "temp_c",
        "dew_point_2m": "dew_point_c",
        "relative_humidity_2m": "relative_humidity_pct",
        "apparent_temperature": "apparent_temp_c",
        "visibility": "visibility_m",
        "wind_speed_10m": "wind_speed_kmh",
        "wind_gusts_10m": "wind_gusts_kmh",
        "wind_direction_10m": "wind_direction_deg",
        "cloud_cover": "cloud_cover_pct",
        "precipitation": "precipitation_mm",
        "pressure_msl": "pressure_msl_hpa",
    })
    full = full.merge(w_sub, on=["station_code", "hour_ts"], how="left")

    # Upstream corridor station weather at previous corridor stop
    full["prev_hour_ts"] = _ist_hour_ts(prev_corr_dep_u)
    w_prev = w_sub[["station_code", "hour_ts", "visibility_m", "fog_severity", "dew_point_spread_c"]].rename(columns={
        "station_code": "prev_corridor_station_code",
        "hour_ts": "prev_hour_ts",
        "visibility_m": "prev_station_visibility_m",
        "fog_severity": "prev_station_fog_severity",
        "dew_point_spread_c": "prev_station_dew_spread_c",
    })
    full = full.merge(w_prev, on=["prev_corridor_station_code", "prev_hour_ts"], how="left")
    full["corridor_min_visibility_m"] = np.fmin(full["visibility_m"], full["prev_station_visibility_m"].fillna(full["visibility_m"]))

    # Delay classification labels for FogGuard AI (XGBoost classifier & regressor)
    d = full["arrival_delay_min"]
    full["delay_class"] = np.select(
        [d <= 15, d <= 60, d <= 180],
        ["ON_TIME", "MINOR", "MODERATE"],
        default="SEVERE",
    )
    full["is_delayed_15"] = (d > 15).astype(int)
    full["is_delayed_60"] = (d > 60).astype(int)

    # Filter strictly to configured date_range on service_date
    full = full[
        (full["service_date"] >= cfg["date_range"]["start_date"])
        & (full["service_date"] <= cfg["date_range"]["end_date"])
    ].copy()

    # Chronological train / val / test split by start_date (no train_key crosses splits!)
    train_dates = sorted(full["start_date"].unique())
    n_d = len(train_dates)
    cut1 = train_dates[int(0.70 * n_d)]
    cut2 = train_dates[int(0.85 * n_d)]
    full["split"] = np.where(
        full["start_date"] < cut1, "train",
        np.where(full["start_date"] < cut2, "val", "test")
    )

    # Build canonical Fog Mode actuals.parquet
    actuals = pd.DataFrame({
        "train_key": full["train_key"],
        "train_number": full["train_number"],
        "category": full["category"],
        "service_date": full["start_date"],
        "stop_seq": full["seq"].astype(int),
        "station_id": full["station_code"],
        "sched_arr_ts": full["sched_arr_ts"].astype("int64"),
        "sched_dep_ts": full["sched_dep_ts"].astype("int64"),
        "actual_arr_ts": full["actual_arr_ts"].astype("int64"),
        "actual_dep_ts": full["actual_dep_ts"].astype("int64"),
        "skipped": False,
        "platform": full["platform"].astype(str),
    }).sort_values(["train_key", "stop_seq"]).reset_index(drop=True)

    drop_cols = [
        "arrival_reported", "departure_reported", "run_quality",
        "sched_ref", "actual_ref", "prev_corridor_sched_arr", "prev_corridor_sched_dep",
        "obs_delay_min", "prev_hour_ts",
    ]
    full = full.drop(columns=[c for c in drop_cols if c in full.columns])
    return full.sort_values(["service_date", "train_key", "seq"]).reset_index(drop=True), actuals


def build_real_journeys(
    cfg: dict[str, Any],
    full: pd.DataFrame,
    actuals: pd.DataFrame,
    seed: int = 42,
) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    station_meta = {s["station_id"]: s for s in cfg["stations"]}
    interchanges = [s["station_id"] for s in cfg["stations"] if s["is_interchange"]]

    # Build train stop index: train_key -> list of stops in order
    stops_by_train: dict[str, list[dict[str, Any]]] = {}
    for row in actuals.itertuples(index=False):
        stops_by_train.setdefault(row.train_key, []).append({
            "stop_seq": int(row.stop_seq),
            "station_id": row.station_id,
            "sched_arr_ts": int(row.sched_arr_ts),
            "sched_dep_ts": int(row.sched_dep_ts),
            "actual_arr_ts": int(row.actual_arr_ts),
            "actual_dep_ts": int(row.actual_dep_ts),
            "platform": str(row.platform),
        })

    # Index departures at each interchange
    dep_index: dict[str, list[tuple[int, str, dict[str, Any], list[dict[str, Any]]]]] = {st: [] for st in interchanges}
    for tk, stops in stops_by_train.items():
        for i, st in enumerate(stops):
            if st["station_id"] in dep_index and i < len(stops) - 1:
                dep_index[st["station_id"]].append((st["sched_dep_ts"], tk, st, stops[i + 1:]))
    for st in dep_index:
        dep_index[st].sort(key=lambda x: x[0])

    # Lookup weather & delay per (train_key, stop_seq)
    meta_map = full.set_index(["train_key", "seq"])[
        ["visibility_m", "fog_severity", "arrival_delay_min", "split"]
    ].to_dict("index")

    profiles = ["FAST", "STANDARD", "STEP_FREE"]
    profile_probs = [0.25, 0.60, 0.15]
    profile_mult = {"FAST": 0.8, "STANDARD": 1.0, "STEP_FREE": 1.5}

    records: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str, str]] = set()
    for tk1, stops1 in stops_by_train.items():
        for idx1, s1 in enumerate(stops1):
            if idx1 == 0:
                continue  # must ride leg 1 from an earlier station
            hub = s1["station_id"]
            if hub not in dep_index:
                continue
            arr_sched = s1["sched_arr_ts"]
            # Find leg-2 candidates departing hub within [5 min, 75 min] after leg-1 scheduled arrival
            cands = [
                item for item in dep_index[hub]
                if item[1] != tk1 and (arr_sched + 300) <= item[0] <= (arr_sched + 4500)
            ]
            if not cands:
                continue
            # Prefer tighter connections (5-35 min)
            for _, tk2, s2, rem_stops2 in cands[:4]:
                # Pick first downstream corridor stop on leg 2
                dest_stop = rem_stops2[0]
                dest = dest_stop["station_id"]
                if dest == stops1[0]["station_id"] or (tk1, tk2, hub) in seen_pairs:
                    continue
                # Nobody changes trains if leg 1 itself continues to the destination
                if any(s["station_id"] == dest for s in stops1[idx1 + 1:]):
                    continue
                seen_pairs.add((tk1, tk2, hub))

                prof = str(rng.choice(profiles, p=profile_probs))
                p1, p2 = s1["platform"], s2["platform"]
                pair_key = f"{min(int(p1), int(p2))}|{max(int(p1), int(p2))}"
                p90_base = station_meta[hub]["transfer_p90_by_platform_pair"].get(
                    pair_key, station_meta[hub]["transfer_p90_default_sec"]
                )
                sigma = 0.30
                median_sec = (p90_base * profile_mult[prof]) / math.exp(1.2816 * sigma)
                transfer_sec = float(np.clip(rng.lognormal(math.log(median_sec), sigma), 60.0, 2400.0))
                if rng.random() < 0.10:
                    transfer_sec += float(rng.uniform(30.0, 120.0))
                transfer_sec = round(transfer_sec, 1)

                made = (s1["actual_arr_ts"] + transfer_sec + 30.0) <= s2["actual_dep_ts"]

                # Count Plan B alternatives: same hub -> dest within (leg2_sched_dep, leg1_actual_arr + 4h]
                plan_b_count = sum(
                    1
                    for dep_ts_b, tk_b, sb, rem_b in dep_index[hub]
                    if tk_b not in (tk1, tk2)
                    and s2["sched_dep_ts"] < dep_ts_b <= (s2["sched_dep_ts"] + 14400)
                    and any(r["station_id"] == dest for r in rem_b)
                )

                m1 = meta_map.get((tk1, s1["stop_seq"]), {})
                m2 = meta_map.get((tk2, s2["stop_seq"]), {})
                jid = "j_" + hashlib.sha256(f"{tk1}|{tk2}|{hub}".encode()).hexdigest()[:12]
                records.append({
                    "journey_id": jid,
                    "service_date": tk1.split("_")[1],
                    "split": m1.get("split", "train"),
                    "leg1_train_key": tk1,
                    "leg1_board_station": stops1[0]["station_id"],
                    "leg1_board_seq": stops1[0]["stop_seq"],
                    "leg1_alight_seq": s1["stop_seq"],
                    "leg1_sched_arr_ts": s1["sched_arr_ts"],
                    "leg1_actual_arr_ts": s1["actual_arr_ts"],
                    "leg1_delay_min": round((s1["actual_arr_ts"] - s1["sched_arr_ts"]) / 60.0, 1),
                    "leg2_train_key": tk2,
                    "leg2_board_seq": s2["stop_seq"],
                    "leg2_alight_seq": dest_stop["stop_seq"],
                    "leg2_sched_dep_ts": s2["sched_dep_ts"],
                    "leg2_actual_dep_ts": s2["actual_dep_ts"],
                    "leg2_delay_min": round((s2["actual_dep_ts"] - s2["sched_dep_ts"]) / 60.0, 1),
                    "interchange_station_id": hub,
                    "dest_station_id": dest,
                    "sched_slack_min": round((s2["sched_dep_ts"] - s1["sched_arr_ts"]) / 60.0, 1),
                    "transfer_profile": prof,
                    "true_transfer_sec": transfer_sec,
                    "made": bool(made),
                    "plan_b_count": int(plan_b_count),
                    "hub_visibility_m": m1.get("visibility_m", np.nan),
                    "hub_fog_severity": m1.get("fog_severity", 0),
                    "leg2_visibility_m": m2.get("visibility_m", np.nan),
                })

    return pd.DataFrame(records)


def build_patchy_feed_steps(
    actuals: pd.DataFrame,
    journeys: pd.DataFrame,
    out_jsonl: Path,
    sample_dates: list[str],
    seed: int = 123,
) -> int:
    """Emit minute-by-minute Fog Mode feed_steps.jsonl with realistic NTES patchiness."""
    rng = np.random.default_rng(seed)
    sub_j = journeys[journeys["service_date"].isin(sample_dates)]
    active_trains = set(sub_j["leg1_train_key"]).union(set(sub_j["leg2_train_key"]))
    sub_a = actuals[actuals["train_key"].isin(active_trains)].copy()
    if sub_a.empty:
        out_jsonl.write_text("", encoding="utf-8")
        return 0

    # Group stops by train
    trains: dict[str, list[dict[str, Any]]] = {}
    for row in sub_a.itertuples(index=False):
        trains.setdefault(row.train_key, []).append({
            "seq": int(row.stop_seq),
            "sched_arr_ts": int(row.sched_arr_ts),
            "sched_dep_ts": int(row.sched_dep_ts),
            "actual_arr_ts": int(row.actual_arr_ts),
            "actual_dep_ts": int(row.actual_dep_ts),
            "platform": str(row.platform),
        })

    # Generate true observation timeline per train (every 60s around active window), then degrade
    events_by_minute: dict[int, list[dict[str, Any]]] = {}
    for tk, stops in trains.items():
        t_start = max(stops[0]["sched_dep_ts"] - 1800, stops[0]["actual_dep_ts"] - 1800)
        t_end = stops[-1]["actual_arr_ts"] + 300
        drop_rate = float(rng.uniform(0.10, 0.40))
        dark_until = 0
        backlog_buffer: list[dict[str, Any]] = []
        backlog_mode = False

        for obs_ts in range(t_start, t_end + 1, 120):
            # Occasional 6-14 min dark period
            if obs_ts >= dark_until and rng.random() < 0.015:
                dark_len = int(rng.integers(360, 840))
                dark_until = obs_ts + dark_len
                backlog_mode = bool(rng.random() < 0.5)
            elif obs_ts < dark_until:
                if not backlog_mode:
                    continue
            else:
                if backlog_buffer:
                    # Flush backlog on exit from dark period
                    flush_minute = ((obs_ts + 59) // 60) * 60
                    for item in backlog_buffer:
                        item["received_ts"] = flush_minute
                        events_by_minute.setdefault(flush_minute, []).append(item)
                    backlog_buffer.clear()

            if obs_ts >= dark_until and rng.random() < drop_rate:
                continue

            # Compute current observed delay at last passed stop
            passed = [s for s in stops if s["actual_arr_ts"] <= obs_ts]
            if passed:
                ref = passed[-1]
                base_delay = ref["actual_arr_ts"] - ref["sched_arr_ts"]
            else:
                base_delay = stops[0]["actual_dep_ts"] - stops[0]["sched_dep_ts"]

            # 1% glitch spike (+5 to +15 min)
            glitch_sec = int(rng.choice([-1, 1]) * rng.integers(300, 900)) if rng.random() < 0.01 else 0

            stop_updates = []
            for s in stops:
                arr_known = s["actual_arr_ts"] <= obs_ts
                dep_known = s["actual_dep_ts"] <= obs_ts
                stop_updates.append({
                    "seq": s["seq"],
                    "arr_delay_sec": int((s["actual_arr_ts"] - s["sched_arr_ts"]) if arr_known else max(-120, base_delay + glitch_sec)),
                    "dep_delay_sec": int((s["actual_dep_ts"] - s["sched_dep_ts"]) if dep_known else max(0, base_delay + glitch_sec)),
                    "arr_actual_ts": s["actual_arr_ts"] if arr_known else None,
                    "dep_actual_ts": s["actual_dep_ts"] if dep_known else None,
                    "skipped": False,
                    "platform": s["platform"],
                })

            lat_sec = int(np.clip(rng.lognormal(math.log(20.0), 0.6), 5, 180))
            rec_ts = obs_ts + lat_sec
            obs_obj = {
                "train_key": tk,
                "observed_ts": obs_ts,
                "received_ts": rec_ts,
                "cancelled": False,
                "stops": stop_updates,
            }
            if obs_ts < dark_until and backlog_mode:
                backlog_buffer.append(obs_obj)
            else:
                bucket = ((rec_ts + 59) // 60) * 60
                events_by_minute.setdefault(bucket, []).append(obs_obj)

        # A train that ends while dark still delivers its backlog once the dark period ends
        flush_minute = ((max(dark_until, t_end) + 59) // 60) * 60
        for item in backlog_buffer:
            item["received_ts"] = flush_minute
            events_by_minute.setdefault(flush_minute, []).append(item)

    if not events_by_minute:
        out_jsonl.write_text("", encoding="utf-8")
        return 0

    min_t, max_t = min(events_by_minute.keys()), max(events_by_minute.keys())
    last_header = min_t
    steps_written = 0
    with open(out_jsonl, "w", encoding="utf-8") as f:
        for t in range(min_t, max_t + 1, 60):
            obs_list = events_by_minute.get(t, [])
            # Simulate rare 4-minute feed outage
            fetch_ok = not ((t // 60) % 720 in {100, 101, 102, 103})
            if fetch_ok and obs_list:
                last_header = t
            line = {
                "as_of_ts": t,
                "fetch_ok": fetch_ok,
                "feed_header_ts": last_header,
                "observations": obs_list if fetch_ok else [],
            }
            f.write(json.dumps(line) + "\n")
            steps_written += 1
    return steps_written


def main() -> None:
    PROC_DIR.mkdir(parents=True, exist_ok=True)
    cfg = load_config()
    edges, zones = ensure_rstgcn()
    weather = fetch_weather_for_corridor(cfg)
    day_paths = download_pjay_days(cfg["date_range"]["start_date"], cfg["date_range"]["end_date"])

    print("Building enriched 16-station train delay + weather dataset...")
    full, actuals = build_corridor_tables(cfg, day_paths, weather, edges, zones)

    main_pq = PROC_DIR / "train_delay_weather_16stations.parquet"
    main_csv = PROC_DIR / "train_delay_weather_16stations.csv"
    actuals_pq = PROC_DIR / "actuals.parquet"
    full.to_parquet(main_pq, index=False)
    full.to_csv(main_csv, index=False)
    actuals.to_parquet(actuals_pq, index=False)

    print("Building real connecting journeys dataset...")
    journeys = build_real_journeys(cfg, full, actuals)
    journeys_pq = PROC_DIR / "journeys.parquet"
    journeys_csv = PROC_DIR / "journeys.csv"
    journeys.to_parquet(journeys_pq, index=False)
    journeys.to_csv(journeys_csv, index=False)

    # Replay files per split (plan §2.5: train/val/test by service date). feed_steps.jsonl keeps the
    # Dec 19-22 2025 peak-fog wave (train split, also the demo); val/test get their 2 foggiest days.
    sample_dates = ["2025-12-19", "2025-12-20", "2025-12-21", "2025-12-22"]
    fog_share = (
        full.assign(fog=full["visibility_m"] < 500)
        .groupby(["split", "start_date"])["fog"].mean()
    )
    split_dates = {"train": sample_dates}
    for split in ("val", "test"):
        split_dates[split] = sorted(fog_share[split].nlargest(2).index)
    n_steps = 0
    for split, dates in split_dates.items():
        name = "feed_steps.jsonl" if split == "train" else f"feed_steps_{split}.jsonl"
        n_steps += build_patchy_feed_steps(actuals, journeys, PROC_DIR / name, dates)

    # Summary stats
    fog_df = full[full["visibility_m"] < 500]
    clear_df = full[full["visibility_m"] >= 1000]
    summary = {
        "corridor_id": cfg["corridor_id"],
        "selected_stations": [s["station_id"] for s in cfg["stations"]],
        "date_range": cfg["date_range"],
        "days_loaded": len(day_paths),
        "weather_hourly_rows": int(len(weather)),
        "train_delay_weather_rows": int(len(full)),
        "unique_train_runs": int(full["train_key"].nunique()),
        "unique_train_numbers": int(full["train_number"].nunique()),
        "split_counts": full["split"].value_counts().to_dict(),
        "delay_class_counts": full["delay_class"].value_counts().to_dict(),
        "fog_vs_clear": {
            "fog_vis_lt_500m_rows": int(len(fog_df)),
            "fog_mean_delay_min": round(float(fog_df["arrival_delay_min"].mean()), 2) if len(fog_df) else None,
            "fog_median_delay_min": round(float(fog_df["arrival_delay_min"].median()), 2) if len(fog_df) else None,
            "clear_vis_ge_1000m_rows": int(len(clear_df)),
            "clear_mean_delay_min": round(float(clear_df["arrival_delay_min"].mean()), 2) if len(clear_df) else None,
            "clear_median_delay_min": round(float(clear_df["arrival_delay_min"].median()), 2) if len(clear_df) else None,
        },
        "journeys_rows": int(len(journeys)),
        "journeys_made_rate": round(float(journeys["made"].mean()), 4) if len(journeys) else None,
        "feed_steps_jsonl_lines": int(n_steps),
        "feed_steps_dates_by_split": split_dates,
        "columns": list(full.columns),
    }
    with open(PROC_DIR / "dataset_summary.json", "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
