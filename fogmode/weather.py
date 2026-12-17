"""Open-Meteo weather & visibility integration for North India fog stations."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import requests

OPEN_METEO_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"


@dataclass
class StationWeather:
    station_id: str
    temp_c: float
    dew_point_c: float
    dew_point_spread_c: float
    relative_humidity_pct: float
    visibility_m: float
    wind_speed_kmh: float
    weather_code: int
    fog_severity: int  # 0=Clear, 1=Mist, 2=Moderate, 3=Dense, 4=Very Dense


def classify_fog_severity(visibility_m: float) -> int:
    """IMD visibility scale: 0 (>1000m), 1 (500-1000m), 2 (200-500m), 3 (50-200m), 4 (<50m)."""
    if visibility_m < 50:
        return 4
    if visibility_m < 200:
        return 3
    if visibility_m < 500:
        return 2
    if visibility_m < 1000:
        return 1
    return 0


def fetch_station_forecast(
    station_id: str,
    lat: float,
    lon: float,
    tz: str = "Asia/Kolkata",
    timeout: int = 10,
) -> dict[str, Any]:
    """Fetch 24h hourly weather & visibility forecast from Open-Meteo."""
    r = requests.get(
        OPEN_METEO_FORECAST_URL,
        params={
            "latitude": lat,
            "longitude": lon,
            "hourly": "temperature_2m,relative_humidity_2m,dew_point_2m,weather_code,wind_speed_10m,visibility",
            "forecast_days": 2,
            "timezone": tz,
        },
        timeout=timeout,
    )
    r.raise_for_status()
    data = r.json()
    data["station_id"] = station_id
    return data
