"""Historical weather for Prayagraj from the Open-Meteo Historical (ERA5 reanalysis) API."""
from __future__ import annotations

from datetime import date

import pandas as pd

from .common import data_path, fetch_json, logger

# Open-Meteo name -> WinterGrid snake_case name (units in the suffix).
RENAME = {
    "time": "date",
    "temperature_2m_max": "temp_max_c",
    "temperature_2m_min": "temp_min_c",
    "temperature_2m_mean": "temp_mean_c",
    "apparent_temperature_max": "apparent_temp_max_c",
    "apparent_temperature_min": "apparent_temp_min_c",
    "apparent_temperature_mean": "apparent_temp_mean_c",
    "relative_humidity_2m_mean": "humidity_mean_pct",
    "wind_speed_10m_max": "wind_speed_max_kmh",
    "wind_speed_10m_mean": "wind_speed_mean_kmh",
    "precipitation_sum": "precipitation_mm",
    "cloud_cover_mean": "cloud_cover_mean_pct",
}


def _year_chunks(start: str, end: str):
    s, e = date.fromisoformat(start), date.fromisoformat(end)
    for y in range(s.year, e.year + 1):
        cs = max(s, date(y, 1, 1))
        ce = min(e, date(y, 12, 31))
        yield cs.isoformat(), ce.isoformat()


def fetch_weather(cfg: dict, refresh: bool = False) -> pd.DataFrame:
    """Fetch daily weather in yearly chunks (cached) and return a tidy DataFrame."""
    w, city, http = cfg["weather"], cfg["city"], cfg["http"]
    cache_dir = data_path(cfg, "cache", "open_meteo")
    frames = []
    for cs, ce in _year_chunks(w["start_date"], w["end_date"]):
        logger.info("Open-Meteo archive %s → %s", cs, ce)
        payload = fetch_json(
            w["base_url"],
            params={
                "latitude": city["latitude"], "longitude": city["longitude"],
                "start_date": cs, "end_date": ce, "timezone": city["timezone"],
                "daily": ",".join(w["daily_variables"]),
            },
            cache_dir=cache_dir, max_retries=http["max_retries"],
            backoff_base_s=http["backoff_base_s"], user_agent=http["user_agent"], refresh=refresh,
        )
        df = pd.DataFrame(payload["daily"])
        df["grid_latitude"] = payload.get("latitude")
        df["grid_longitude"] = payload.get("longitude")
        df["grid_elevation_m"] = payload.get("elevation")
        frames.append(df)

    df = pd.concat(frames, ignore_index=True).rename(columns=RENAME)
    df["date"] = pd.to_datetime(df["date"]).dt.date.astype(str)
    df.insert(1, "city", city["name"])
    df["source"] = "open-meteo-archive (ERA5/ERA5-Land reanalysis)"
    df["data_type"] = "real"
    return df


def save_weather(cfg: dict, refresh: bool = False):
    df = fetch_weather(cfg, refresh=refresh)
    out = data_path(cfg, "raw", "weather_history.csv")
    df.to_csv(out, index=False)
    logger.info("wrote %s (%d rows)", out, len(df))
    return out, df


def clean_weather(df: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Deduplicate, validate physical ranges, fill short gaps by interpolation."""
    report = {"input_rows": len(df)}
    df = df.copy()
    df["date"] = pd.to_datetime(df["date"])
    df = df.drop_duplicates(subset="date", keep="first").sort_values("date")
    report["duplicates_removed"] = report["input_rows"] - len(df)

    # Reindex to a continuous daily calendar so gaps are explicit.
    full = pd.date_range(df["date"].min(), df["date"].max(), freq="D")
    df = df.set_index("date").reindex(full).rename_axis("date").reset_index()
    report["missing_dates_added"] = int(len(df) - (report["input_rows"] - report["duplicates_removed"]))

    bounds = {
        "temp_max_c": (-10, 50), "temp_min_c": (-10, 50), "temp_mean_c": (-10, 50),
        "apparent_temp_max_c": (-25, 60), "apparent_temp_min_c": (-25, 60),
        "apparent_temp_mean_c": (-25, 60), "humidity_mean_pct": (0, 100),
        "wind_speed_max_kmh": (0, 150), "wind_speed_mean_kmh": (0, 150),
        "precipitation_mm": (0, 500), "cloud_cover_mean_pct": (0, 100),
    }
    invalid = 0
    for col, (lo, hi) in bounds.items():
        bad = df[col].notna() & ~df[col].between(lo, hi)
        invalid += int(bad.sum())
        df.loc[bad, col] = pd.NA
    bad_order = df["temp_min_c"] > df["temp_max_c"]
    invalid += int(bad_order.sum())
    df.loc[bad_order, ["temp_min_c", "temp_max_c"]] = pd.NA
    report["invalid_values_nulled"] = invalid

    num = list(bounds)
    report["missing_before_fill"] = int(df[num].isna().sum().sum())
    df[num] = df[num].astype(float).interpolate(limit=3, limit_direction="both")
    report["missing_after_fill"] = int(df[num].isna().sum().sum())
    for c in ["city", "source", "data_type"]:
        df[c] = df[c].ffill().bfill()
    return df, report
