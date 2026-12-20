"""Leakage-safe feature engineering.

Forecast convention: a prediction for day *t* is made at the end of day *t-1*.
Every weather and demand feature therefore uses information up to and including
*t-1* only (``.shift(1)`` after any rolling window). Same-day observed weather and
same-day demand are never features; same-day demand appears only as ``target_*``.
The temperature climatology used for anomalies is fitted on training-period dates only.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .common import distance_matrix_km
from .synthetic import consecutive_run, winter_season

DEMAND_ITEMS = ["blankets", "food_packages", "warm_clothing", "shelter_beds"]
TARGET_COLS = [f"target_{i}" for i in DEMAND_ITEMS]


# --------------------------------------------------------------------------- zone (static)
def zone_access_features(cfg: dict, zones, demo: pd.DataFrame, centres: pd.DataFrame,
                         shelters: pd.DataFrame) -> pd.DataFrame:
    s = cfg["synthetic"]
    z = demo.merge(zones[["zone_id", "centroid_lat", "centroid_lon", "road_density_km_per_km2"]], on="zone_id")
    d_c = distance_matrix_km(z.centroid_lat, z.centroid_lon, centres.latitude, centres.longitude)
    d_s = distance_matrix_km(z.centroid_lat, z.centroid_lon, shelters.latitude, shelters.longitude)
    in_c, in_s = d_c <= s["resource_radius_km"], d_s <= s["shelter_radius_km"]

    out = pd.DataFrame({"zone_id": z.zone_id})
    out["dist_nearest_donation_centre_km"] = d_c.min(axis=1).round(3)
    out["dist_nearest_shelter_km"] = d_s.min(axis=1).round(3)
    out["donation_centres_within_radius"] = in_c.sum(axis=1)
    out["shelters_within_radius"] = in_s.sum(axis=1)
    out["shelter_beds_within_radius"] = in_s @ shelters.capacity_beds.values
    pop_k = z.population.values / 1000
    for item in ["blankets", "food_packages", "warm_clothing"]:
        out[f"{item}_stock_per_1000_pop"] = ((in_c @ centres[f"{item}_stock"].values) / pop_k).round(3)
    out["resource_stock_per_capita"] = ((in_c @ centres.available_stock_total.values) / z.population.values).round(4)
    # 0–1 score: bed coverage of the homeless population (60%) and proximity of the nearest shelter (40%).
    coverage = np.clip(out.shelter_beds_within_radius / np.maximum(z.homeless_population, 1), 0, 1)
    out["shelter_accessibility_score"] = (0.6 * coverage + 0.4 * np.exp(-out.dist_nearest_shelter_km / 2.0)).round(4)
    return out


def demographic_ratios(demo: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame({
        "zone_id": demo.zone_id,
        "elderly_ratio": (demo.elderly_population / demo.population).round(5),
        "homeless_ratio": (demo.homeless_population / demo.population).round(5),
        "low_income_household_ratio": (demo.low_income_households / demo.households).round(5),
        "outdoor_worker_ratio": (demo.outdoor_workers / demo.population).round(5),
    })


# --------------------------------------------------------------------------- weather (daily)
def doy_climatology(weather: pd.DataFrame, train_end: pd.Timestamp, col="temp_mean_c", window=15) -> pd.Series:
    """Smoothed day-of-year mean using only dates <= train_end (no future leakage)."""
    w = weather[weather["date"] <= train_end]
    doy = w["date"].dt.dayofyear.clip(upper=365)
    clim = w.groupby(doy)[col].mean().reindex(range(1, 366)).interpolate(limit_direction="both")
    ext = pd.concat([clim.iloc[-window:], clim, clim.iloc[:window]])
    smooth = ext.rolling(window, center=True, min_periods=1).mean().iloc[window:-window]
    smooth.index = range(1, 366)
    return smooth


def weather_features(cfg: dict, weather: pd.DataFrame, train_end: pd.Timestamp) -> pd.DataFrame:
    """One row per date; every column describes days <= t-1 relative to the row's date t."""
    w = weather.sort_values("date").reset_index(drop=True).copy()
    clim = doy_climatology(w, train_end)
    w["temp_anomaly_c"] = w["temp_mean_c"] - w["date"].dt.dayofyear.clip(upper=365).map(clim).values
    w["tmin_anomaly_c"] = w["temp_min_c"] - w["date"].dt.dayofyear.clip(upper=365).map(
        doy_climatology(w, train_end, "temp_min_c")).values
    w["diurnal_range_c"] = w["temp_max_c"] - w["temp_min_c"]
    w["cold_run"] = consecutive_run(w["temp_min_c"] < cfg["weather"]["cold_day_tmin_threshold_c"])

    f = pd.DataFrame({"date": w["date"]})
    lag1 = {"temp_min_c": "temp_min_c_lag1", "temp_max_c": "temp_max_c_lag1", "temp_mean_c": "temp_mean_c_lag1",
            "apparent_temp_min_c": "apparent_temp_min_c_lag1", "apparent_temp_mean_c": "apparent_temp_mean_c_lag1",
            "apparent_temp_max_c": "apparent_temp_max_c_lag1", "humidity_mean_pct": "humidity_mean_pct_lag1",
            "wind_speed_max_kmh": "wind_speed_max_kmh_lag1", "wind_speed_mean_kmh": "wind_speed_mean_kmh_lag1",
            "precipitation_mm": "precipitation_mm_lag1", "cloud_cover_mean_pct": "cloud_cover_mean_pct_lag1",
            "diurnal_range_c": "diurnal_range_c_lag1", "temp_anomaly_c": "temp_anomaly_c_lag1",
            "tmin_anomaly_c": "tmin_anomaly_c_lag1", "cold_run": "consecutive_cold_days_lag1"}
    for src, dst in lag1.items():
        f[dst] = w[src].shift(1)
    for col, short in [("temp_mean_c", "temp_mean"), ("temp_min_c", "temp_min"),
                       ("apparent_temp_mean_c", "apparent_temp_mean"), ("temp_anomaly_c", "temp_anomaly")]:
        for k in (3, 7):
            f[f"{short}_roll{k}_c"] = w[col].rolling(k, min_periods=k).mean().shift(1)
    f["precipitation_sum_7d_mm"] = w["precipitation_mm"].rolling(7, min_periods=7).sum().shift(1)
    f["cold_days_last_7d"] = (w["temp_min_c"] < cfg["weather"]["cold_day_tmin_threshold_c"]) \
        .astype(int).rolling(7, min_periods=7).sum().shift(1)
    num = f.columns.drop("date")
    f[num] = f[num].round(3)
    return f


# --------------------------------------------------------------------------- demand lags
def demand_lag_features(demand: pd.DataFrame, shelter_beds_nearby: pd.Series) -> pd.DataFrame:
    """Lags computed within (zone, season) so the first days of a season never see last winter."""
    d = demand.sort_values(["zone_id", "date"]).copy()
    g = d.groupby(["zone_id", "season"], sort=False)
    for item in DEMAND_ITEMS:
        col = f"{item}_demand"
        d[f"{item}_lag1"] = g[col].shift(1)
        d[f"{item}_lag7"] = g[col].shift(7)
        d[f"{item}_roll7_mean"] = g[col].transform(lambda s: s.shift(1).rolling(7, min_periods=7).mean()).round(3)
    beds = d["zone_id"].map(shelter_beds_nearby).replace(0, np.nan)
    d["shelter_occupancy_pressure_lag1"] = (d["shelter_beds_lag1"] / beds).round(4)
    return d


# --------------------------------------------------------------------------- splits
def chronological_split_dates(dates: pd.Series, cfg: dict):
    """Split unique dates 70/15/15 in time order; every zone of a date lands in the same split."""
    u = np.sort(pd.Series(dates).unique())
    n = len(u)
    n_tr = int(round(n * cfg["splits"]["train"]))
    n_va = int(round(n * cfg["splits"]["validation"]))
    return u[:n_tr], u[n_tr:n_tr + n_va], u[n_tr + n_va:]


def season_of(dates: pd.Series) -> pd.Series:
    return winter_season(pd.to_datetime(dates))
