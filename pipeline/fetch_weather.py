"""Phase 2. Fetch hourly weather (incl. visibility) for each 0.25° weather cell (design.md §2, D2).

Source: Open-Meteo Historical Forecast API. One request per cell, cached in data/raw/weather/<cell>_<start>_<end>.parquet,
so a re-run never fetches a cell twice. Called by prepare.py; can also run alone once stations.parquet exists:
    python pipeline/fetch_weather.py
"""
import json
import pathlib
import time

import numpy as np
import pandas as pd
import requests

ROOT = pathlib.Path(__file__).resolve().parents[1]
CACHE = ROOT / "data" / "raw" / "weather"
URL = "https://historical-forecast-api.open-meteo.com/v1/forecast"
VARS = ["visibility", "weather_code", "temperature_2m", "relative_humidity_2m", "dew_point_2m", "precipitation", "wind_speed_10m"]
RENAME = {"visibility": "vis_m", "temperature_2m": "temp_c", "relative_humidity_2m": "rh_pct", "dew_point_2m": "dew_c",
          "precipitation": "precip_mm", "wind_speed_10m": "wind_kmh"}


def cell_id(lat, lon, deg):
    """Nearest grid point, e.g. '26.50_80.25'. Vectorised over pandas Series."""
    r = lambda x: (np.round(x / deg) * deg).round(2)
    return r(lat).map("{:.2f}".format) + "_" + r(lon).map("{:.2f}".format)


def fetch_cell(cell, w):
    path = CACHE / f"{cell}_{w['start_date']}_{w['end_date']}.parquet"  # date range in the name: a new range refetches
    if path.exists():
        return pd.read_parquet(path)
    lat, lon = cell.split("_")
    q = {"latitude": lat, "longitude": lon, "start_date": w["start_date"], "end_date": w["end_date"],
         "hourly": ",".join(VARS), "timezone": "GMT"}
    for attempt in range(5):
        r = requests.get(URL, params=q, timeout=120)
        if r.status_code == 429:  # rate limited: back off and retry
            time.sleep(60 * (attempt + 1))
            continue
        r.raise_for_status()
        break
    else:
        raise RuntimeError(f"weather fetch for {cell} kept hitting the rate limit")
    h = r.json()["hourly"]
    df = pd.DataFrame(h).rename(columns=RENAME)
    df["hour_ts"] = pd.to_datetime(df.pop("time"), utc=True).astype("int64") // 10**9
    expected = (pd.Timestamp(w["end_date"]) - pd.Timestamp(w["start_date"])).days * 24 + 24
    if len(df) != expected:
        raise RuntimeError(f"{cell}: got {len(df)} hours, expected {expected}")
    CACHE.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path, index=False)
    time.sleep(w["pause_s"])
    return df


def fetch_all(cells, params):
    w = params["weather"]
    frames = []
    for n, cell in enumerate(sorted(cells), 1):
        df = fetch_cell(cell, w)
        frames.append(df.assign(cell_id=cell))
        print(f"\r  weather cells {n}/{len(cells)}", end="", flush=True)
    print()
    wx = pd.concat(frames, ignore_index=True).sort_values(["cell_id", "hour_ts"])
    b = w["severity_bounds_m"]  # [1000, 500, 200]
    # Before Oct 2025 the forecast model reports visibility at its 24,140 m ceiling almost every hour, later it varies
    # (median ~10-15 km). Capping at vis_cap_m stops the model learning "before vs after October" instead of fog;
    # fog (< 1 km) and severity are unaffected by the cap.
    wx["vis_m"] = wx.vis_m.clip(upper=w["vis_cap_m"])
    wx["fog"] = (wx.vis_m < w["fog_vis_m"]).astype("int8")
    wx["fog_severity"] = ((wx.vis_m < b[0]).astype(int) + (wx.vis_m < b[1]) + (wx.vis_m < b[2])).astype("int8")
    g = wx.groupby("cell_id")
    wx["fog_hours_12h"] = g.fog.transform(lambda s: s.rolling(12, min_periods=1).sum()).astype("int16")
    wx["precip_3h"] = g.precip_mm.transform(lambda s: s.rolling(3, min_periods=1).sum())
    return wx.reset_index(drop=True)


if __name__ == "__main__":
    params = json.loads((ROOT / "config" / "params.json").read_text())
    st = pd.read_parquet(ROOT / "data" / "processed" / "stations.parquet")
    wx = fetch_all(set(st.cell_id), params)
    wx.to_parquet(ROOT / "data" / "processed" / "weather_hourly.parquet", index=False)
    print(f"weather_hourly: {len(wx):,} rows, {wx.cell_id.nunique()} cells")
