"""Phase 2, step 7. Fetch hourly Open-Meteo archive data for each 0.25° weather cell (design.md §2, D2).

Caches one file per cell in data/raw/weather/ and never fetches a cached cell twice, so an interrupted run
can simply be restarted. Then writes data/processed/weather_hourly.parquet with fog_proxy, precip_3h and
fog_hours_12h.

Run after prepare.py: python pipeline/fetch_weather.py
"""
import json
import sys
import time
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq
import requests

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "data" / "raw" / "weather"
PROCESSED = ROOT / "data" / "processed"
URL = "https://archive-api.open-meteo.com/v1/archive"
VARS = ["temperature_2m", "relative_humidity_2m", "dew_point_2m", "precipitation", "wind_speed_10m"]
# A one-year hourly request costs ~26 of the free tier's 600 call-units per minute, so stay under ~20 a minute.
PAUSE_SEC = 3.5


def fetch_cell(cell_id: str, start: str, end: str) -> pd.DataFrame:
    lat, lon = (float(x) for x in cell_id.split("_"))
    params = {"latitude": lat, "longitude": lon, "start_date": start, "end_date": end,
              "hourly": ",".join(VARS), "timezone": "Asia/Kolkata"}
    for attempt in range(6):
        r = requests.get(URL, params=params, timeout=60)
        if r.status_code == 200:
            h = r.json()["hourly"]
            df = pd.DataFrame(h)
            if len(df) == 0 or df[VARS].isna().all().any():
                raise RuntimeError(f"{cell_id}: empty variable in response")
            return df
        if r.status_code in (429, 500, 502, 503, 504):
            wait = 60 * (attempt + 1)
            print(f"  {cell_id}: HTTP {r.status_code}, waiting {wait}s")
            time.sleep(wait)
            continue
        raise RuntimeError(f"{cell_id}: HTTP {r.status_code} {r.text[:200]}")
    raise RuntimeError(f"{cell_id}: gave up after retries")


def derive(df: pd.DataFrame, fp: dict) -> pd.DataFrame:
    df = df.sort_values("time").reset_index(drop=True)
    fog = ((df["relative_humidity_2m"] >= fp["rh_min"]) & (df["wind_speed_10m"] <= fp["wind_max_kmh"])
           & (df["temperature_2m"] - df["dew_point_2m"] <= fp["spread_max_c"])
           & (df["precipitation"] <= fp["precip_max_mm"]) & (df["temperature_2m"] <= fp["temp_max_c"]))
    df["fog_proxy"] = fog.astype("int8")
    # Current hour and earlier only (design.md §5.2)
    df["precip_3h"] = df["precipitation"].rolling(3, min_periods=1).sum()
    df["fog_hours_12h"] = df["fog_proxy"].rolling(12, min_periods=1).sum().astype("int16")
    # Times come back in IST without an offset; hour_ts is the UTC epoch second the IST hour starts
    df["hour_ts"] = (pd.to_datetime(df["time"]).astype("int64") // 10**9 - 19800).astype("int64")
    return df.drop(columns="time")


def main() -> int:
    p = json.loads((ROOT / "config" / "params.json").read_text(encoding="utf-8"))
    stn = pd.read_parquet(PROCESSED / "stations.parquet")
    cells = sorted(stn.loc[stn["in_window"], "cell_id"].dropna().unique())
    start = p["split"]["train"][0]
    # Runs that start on the last test date go on for up to 3 more days
    end = (pd.Timestamp(p["split"]["test"][1]) + pd.Timedelta(days=3)).strftime("%Y-%m-%d")
    expected = len(pd.date_range(start, end, freq="D")) * 24
    CACHE.mkdir(parents=True, exist_ok=True)
    todo = [c for c in cells if not (CACHE / f"{c}.parquet").exists()
            or pq.read_metadata(CACHE / f"{c}.parquet").num_rows != expected]  # cached for another date range
    print(f"{len(cells)} cells, {len(todo)} to fetch")
    for i, c in enumerate(todo, 1):
        df = fetch_cell(c, start, end)
        df.to_parquet(CACHE / f"{c}.parquet", index=False)
        print(f"  [{i}/{len(todo)}] {c}: {len(df)} hours")
        time.sleep(PAUSE_SEC)

    parts = []
    for c in cells:
        df = derive(pd.read_parquet(CACHE / f"{c}.parquet"), p["fog_proxy"])
        df.insert(0, "cell_id", c)
        parts.append(df)
    w = pd.concat(parts, ignore_index=True)
    short = w.groupby("cell_id").size().loc[lambda s: s != expected]
    if len(short):
        raise RuntimeError(f"cells with missing hours: {short.to_dict()}")
    w.to_parquet(PROCESSED / "weather_hourly.parquet", index=False)
    monthly = w.assign(m=pd.to_datetime(w["hour_ts"] + 19800, unit="s").dt.strftime("%Y-%m")).groupby("m")["fog_proxy"].mean()
    print("fog-proxy share of cell-hours by month:", (monthly * 100).round(2).to_dict())
    return 0


if __name__ == "__main__":
    sys.exit(main())
