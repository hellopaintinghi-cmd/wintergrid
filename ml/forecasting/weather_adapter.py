"""Open-Meteo forecast adapter (https://open-meteo.com/en/docs) for the next 72 h in Prayagraj.

Returns a daily table in WinterGrid's weather column names, with issuance/retrieval timestamps.
Responses are cached on disk (TTL). Network failures fall back to an explicit, labelled offline
scenario. Forecasts are never fabricated silently.
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import requests

from ml.preprocessing.common import PROJECT_ROOT

log = logging.getLogger("wintergrid.forecasting")
API_TO_WG = {"temperature_2m_max": "temp_max_c", "temperature_2m_min": "temp_min_c",
             "temperature_2m_mean": "temp_mean_c", "apparent_temperature_mean": "apparent_temp_mean_c",
             "relative_humidity_2m_mean": "humidity_mean_pct", "wind_speed_10m_max": "wind_speed_max_kmh",
             "precipitation_sum": "precipitation_mm"}
BOUNDS = {"temp_max_c": (-15, 50), "temp_min_c": (-15, 50), "temp_mean_c": (-15, 50),
          "apparent_temp_mean_c": (-30, 60), "humidity_mean_pct": (0, 100), "wind_speed_max_kmh": (0, 200),
          "precipitation_mm": (0, 500)}


class WeatherForecastError(RuntimeError):
    pass


@dataclass
class WeatherForecast:
    table: pd.DataFrame               # date + WinterGrid weather columns
    source: str                       # "open-meteo" | "cache" | "offline_scenario"
    retrieved_utc: str
    model_run_note: str

    def to_dict(self) -> dict:
        t = self.table.assign(date=self.table.date.dt.strftime("%Y-%m-%d"))
        return {"source": self.source, "retrieved_utc": self.retrieved_utc, "note": self.model_run_note,
                "days": t.to_dict(orient="records")}


def validate_table(df: pd.DataFrame) -> pd.DataFrame:
    if "date" not in df:
        raise WeatherForecastError("forecast table needs a 'date' column")
    df = df.copy()
    df["date"] = pd.to_datetime(df["date"])
    for c, (lo, hi) in BOUNDS.items():
        if c in df:
            bad = df[c].notna() & ~df[c].between(lo, hi)
            if bad.any():
                raise WeatherForecastError(f"{c} outside plausible range [{lo}, {hi}]: {df.loc[bad, c].tolist()}")
    return df


class OpenMeteoForecastAdapter:
    def __init__(self, fcfg: dict, latitude: float, longitude: float, tz: str = "Asia/Kolkata",
                 cache_dir: Path | None = None, session: requests.Session | None = None):
        self.c = fcfg["weather_api"]
        self.lat, self.lon, self.tz = latitude, longitude, tz
        self.cache_dir = cache_dir or PROJECT_ROOT / "data" / "cache" / "forecast_weather"
        self.session = session or requests.Session()

    def _cache_file(self) -> Path:
        return self.cache_dir / f"forecast_{self.lat:.3f}_{self.lon:.3f}.json"

    def fetch(self, days: int = 4, use_cache: bool = True) -> WeatherForecast:
        """Today + next `days-1` days. Raises WeatherForecastError if the API and the cache both fail."""
        cf = self._cache_file()
        if use_cache and cf.exists():
            blob = json.loads(cf.read_text())
            age_h = (datetime.now(timezone.utc) - datetime.fromisoformat(blob["retrieved_utc"])).total_seconds() / 3600
            if age_h <= self.c["cache_ttl_hours"]:
                return self._parse(blob["payload"], "cache", blob["retrieved_utc"])
        params = {"latitude": self.lat, "longitude": self.lon, "timezone": self.tz, "forecast_days": days,
                  "daily": ",".join(self.c["daily"])}
        last = None
        for attempt in range(self.c["max_retries"]):
            try:
                r = self.session.get(self.c["base_url"], params=params, timeout=self.c["timeout_s"])
                if r.status_code >= 500 or r.status_code == 429:
                    raise WeatherForecastError(f"HTTP {r.status_code}")
                r.raise_for_status()
                payload = r.json()
                if payload.get("error"):
                    raise WeatherForecastError(payload.get("reason", "API error"))
                ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                cf.write_text(json.dumps({"retrieved_utc": ts, "payload": payload}))
                return self._parse(payload, "open-meteo", ts)
            except (requests.RequestException, ValueError, WeatherForecastError) as e:
                last = e
                log.warning("forecast API attempt %d failed: %s", attempt + 1, e)
                time.sleep(min(2 ** attempt, 4))
        if cf.exists():                                         # stale cache is better than nothing
            blob = json.loads(cf.read_text())
            fc = self._parse(blob["payload"], "cache", blob["retrieved_utc"])
            fc.model_run_note += " (STALE cache: API unreachable)"
            return fc
        raise WeatherForecastError(f"forecast API unavailable and no cache: {last}")

    def _parse(self, payload: dict, source: str, retrieved: str) -> WeatherForecast:
        d = payload["daily"]
        df = pd.DataFrame({"date": d["time"], **{API_TO_WG[k]: d[k] for k in self.c["daily"] if k in d}})
        return WeatherForecast(validate_table(df), source, retrieved,
                               "Open-Meteo best-match NWP forecast; issued at most ~hours before retrieval")


def offline_scenario(start: pd.Timestamp, base: dict[str, float], temperature_delta_c: float = 0.0,
                     days: int = 4) -> WeatherForecast:
    """Explicit OFFLINE fallback: a labelled hypothetical forecast built from given base conditions."""
    rows = []
    for i in range(days):
        r = {"date": start + timedelta(days=i), **base}
        for c in ("temp_max_c", "temp_min_c", "temp_mean_c", "apparent_temp_mean_c"):
            if c in r and r[c] is not None:
                r[c] = r[c] + temperature_delta_c
        rows.append(r)
    return WeatherForecast(validate_table(pd.DataFrame(rows)), "offline_scenario",
                           datetime.now(timezone.utc).isoformat(timespec="seconds"),
                           "HYPOTHETICAL offline scenario, not a real forecast")
