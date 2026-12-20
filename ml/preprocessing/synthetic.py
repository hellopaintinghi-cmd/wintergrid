"""Reproducible synthetic / estimated datasets (seed from config, default 42).

Nothing here is an observation. Every output carries a ``data_type`` column
("estimated" or "synthetic") and the assumptions are listed in docs/data_sources.md.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .common import distance_matrix_km, haversine_km

VEHICLES = {  # type: (probability, capacity in "relief units")
    "none": (0.30, 0), "bicycle": (0.12, 10), "two_wheeler": (0.35, 25),
    "car": (0.18, 60), "van": (0.05, 200),
}


def _rng(cfg: dict, offset: int = 0) -> np.random.Generator:
    # One independent stream per dataset so changing one count does not reshuffle the others.
    return np.random.default_rng(cfg["project"]["random_seed"] + offset)


def _point_in_zone(rng, zone_row, margin=0.1):
    minx, miny, maxx, maxy = zone_row.geometry.bounds
    dx, dy = (maxx - minx) * margin, (maxy - miny) * margin
    return (round(float(rng.uniform(miny + dy, maxy - dy)), 6),
            round(float(rng.uniform(minx + dx, maxx - dx)), 6))


# --------------------------------------------------------------------------- demographics
def generate_demographics(cfg: dict, zones) -> pd.DataFrame:
    rng, s, city = _rng(cfg, 1), cfg["synthetic"], cfg["city"]
    dist_c = haversine_km(city["latitude"], city["longitude"], zones.centroid_lat.values, zones.centroid_lon.values)
    centrality = 1 - (dist_c - dist_c.min()) / (dist_c.max() - dist_c.min())

    # Population weight: OSM road density (real) where available, else centrality proxy.
    if zones["road_density_km_per_km2"].notna().all() and zones["road_density_km_per_km2"].max() > 0:
        w = zones["road_density_km_per_km2"].values.astype(float)
        weight_basis = "osm_road_density"
    else:
        w = np.exp(-dist_c / 4.0)
        weight_basis = "distance_to_centre"
    w = w / w.max()
    w = np.maximum(w, cfg["zones"]["min_population_weight"]) * rng.lognormal(0, 0.2, len(w))
    pop = np.round(city["population_estimate"] * w / w.sum()).astype(int)

    def ratio(key, tilt):  # tilt in [-1,1] shifts the draw towards hi (+) or lo (-)
        lo, hi = s[key]
        u = np.clip(rng.uniform(0, 1, len(zones)) * 0.6 + 0.4 * (0.5 + 0.5 * tilt), 0, 1)
        return lo + (hi - lo) * u

    elderly_r = ratio("elderly_ratio", centrality * 0.4)
    homeless_r = ratio("homeless_ratio", 2 * centrality - 1)         # station / Sangam core
    low_inc_r = ratio("low_income_ratio", 1 - 2 * centrality)         # peri-urban fringe
    outdoor_r = np.clip(ratio("outdoor_worker_ratio", 0) * 0.7 + 0.3 * low_inc_r * 0.6, 0, 1)

    households = np.maximum(1, np.round(pop / (s["avg_household_size"] * rng.uniform(0.9, 1.1, len(pop))))).astype(int)
    df = pd.DataFrame({
        "zone_id": zones.zone_id.values,
        "population": pop,
        "area_km2": zones.area_km2.values,
        "households": households,
        "elderly_population": np.round(pop * elderly_r).astype(int),
        "homeless_population": np.round(pop * homeless_r).astype(int),
        "low_income_households": np.round(households * low_inc_r).astype(int),
        "outdoor_workers": np.round(pop * outdoor_r).astype(int),
    })
    df["population_density_per_km2"] = (df.population / df.area_km2).round(1)
    df["centrality_index"] = centrality.round(4)
    df["population_weight_basis"] = weight_basis
    df["population_data_type"] = "estimated"
    df["data_type"] = "synthetic"
    return df


# --------------------------------------------------------------------------- donation centres
def generate_donation_centres(cfg: dict, zones, demo: pd.DataFrame) -> pd.DataFrame:
    rng, n = _rng(cfg, 2), cfg["synthetic"]["n_donation_centres"]
    p = demo.population / demo.population.sum()
    zidx = rng.choice(len(zones), size=n, replace=False, p=p.values)
    rows = []
    for i, zi in enumerate(zidx, 1):
        lat, lon = _point_in_zone(rng, zones.iloc[zi])
        vehicles = int(rng.integers(1, 6))
        blankets, food, cloth = (int(rng.integers(300, 2500)), int(rng.integers(500, 4000)),
                                 int(rng.integers(200, 1800)))
        rows.append({
            "centre_id": f"DC{i:02d}", "centre_name": f"Demo Donation Centre {i:02d}",
            "zone_id": zones.iloc[zi].zone_id, "latitude": lat, "longitude": lon,
            "blankets_stock": blankets, "food_packages_stock": food, "warm_clothing_stock": cloth,
            "available_stock_total": blankets + food + cloth,
            "storage_capacity_units": int((blankets + food + cloth) * rng.uniform(1.2, 2.0)),
            "vehicle_count": vehicles,
            "vehicle_capacity_units": int(vehicles * rng.choice([60, 120, 200])),
            "operating_hours": rng.choice(["08:00-20:00", "09:00-18:00", "07:00-22:00"]),
            "data_type": "synthetic",
        })
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- shelters
def generate_shelters(cfg: dict, zones, demo: pd.DataFrame) -> pd.DataFrame:
    rng, n = _rng(cfg, 3), cfg["synthetic"]["n_shelters"]
    p = (demo.homeless_population + 1) / (demo.homeless_population + 1).sum()
    zidx = rng.choice(len(zones), size=n, replace=True, p=p.values)
    rows = []
    for i, zi in enumerate(zidx, 1):
        lat, lon = _point_in_zone(rng, zones.iloc[zi])
        cap = int(rng.integers(3, 16) * 10)
        occ = int(round(cap * rng.uniform(0.35, 0.98)))
        night_only = rng.random() < 0.7
        rows.append({
            "shelter_id": f"SH{i:02d}", "shelter_name": f"Demo Night Shelter {i:02d}",
            "zone_id": zones.iloc[zi].zone_id, "latitude": lat, "longitude": lon,
            "capacity_beds": cap, "current_occupancy": occ, "occupancy_rate": round(occ / cap, 3),
            "blankets_required": int(max(0, round(cap * 1.5 - rng.integers(0, cap)))),
            "food_packages_required_daily": int(occ * 2),
            "warm_clothing_required": int(round(occ * rng.uniform(0.2, 0.6))),
            "opening_time": "18:00" if night_only else "00:00",
            "closing_time": "08:00" if night_only else "23:59",
            "is_24x7": not night_only,
            "has_heating": bool(rng.random() < 0.4),
            "data_type": "synthetic",
        })
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- volunteers
def generate_volunteers(cfg: dict, zones, demo: pd.DataFrame, centres: pd.DataFrame) -> pd.DataFrame:
    rng, n = _rng(cfg, 4), cfg["synthetic"]["n_volunteers"]
    p = demo.population / demo.population.sum()
    zidx = rng.choice(len(zones), size=n, replace=True, p=p.values)
    vtypes = list(VEHICLES)
    vprob = np.array([VEHICLES[v][0] for v in vtypes])
    rows = []
    for i, zi in enumerate(zidx, 1):
        lat, lon = _point_in_zone(rng, zones.iloc[zi], margin=0.02)
        vt = rng.choice(vtypes, p=vprob / vprob.sum())
        status = rng.choice(["available", "assigned", "inactive"], p=[0.55, 0.30, 0.15])
        d = haversine_km(lat, lon, centres.latitude.values, centres.longitude.values)
        rows.append({
            "volunteer_id": f"V{i:03d}", "home_zone_id": zones.iloc[zi].zone_id,
            "latitude": lat, "longitude": lon,
            "availability": rng.choice(["weekdays", "weekends", "evenings", "flexible"], p=[0.3, 0.25, 0.25, 0.2]),
            "available_hours_per_week": int(rng.integers(4, 25)),
            "vehicle_type": vt, "vehicle_capacity_units": VEHICLES[vt][1],
            "assignment_status": status,
            "assigned_centre_id": centres.centre_id.values[int(np.argmin(d))] if status == "assigned" else None,
            "data_type": "synthetic",
        })
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- demand
def consecutive_run(mask: pd.Series) -> pd.Series:
    """Length of the current run of True values (0 where False)."""
    grp = (~mask).cumsum()
    return mask.astype(int).groupby(grp).cumsum()


def winter_season(dates: pd.Series) -> pd.Series:
    start_year = np.where(dates.dt.month >= 7, dates.dt.year, dates.dt.year - 1)
    return pd.Series([f"{y}-{str(y + 1)[-2:]}" for y in start_year], index=dates.index)


def generate_demand(cfg: dict, demo: pd.DataFrame, weather: pd.DataFrame) -> pd.DataFrame:
    """Zone × winter-day demand. Ground truth uses SAME-DAY weather (forecast features never do)."""
    rng, m, s = _rng(cfg, 5), cfg["demand_model"], cfg["synthetic"]
    w = weather.copy()
    w["date"] = pd.to_datetime(w["date"])
    w = w.sort_values("date").reset_index(drop=True)
    w["cold_run"] = consecutive_run(w["temp_min_c"] < cfg["weather"]["cold_day_tmin_threshold_c"])
    w = w[w["date"].dt.month.isin(cfg["weather"]["winter_months"])]
    # Keep complete seasons only: a season (Nov–Feb) must start on/after the weather start date.
    season_start = pd.to_datetime(winter_season(w["date"]).str[:4] + "-11-01")
    w = w[season_start >= pd.Timestamp(cfg["weather"]["start_date"])].reset_index(drop=True)

    cold = np.maximum(0, m["comfort_apparent_temp_c"] - w["apparent_temp_mean_c"].values) + 1.0
    weather_mult = (cold * (1 + m["persistence_bonus_per_cold_day"] * np.minimum(w["cold_run"].values, 10))
                    * (1 + m["rain_bonus_per_mm"] * np.minimum(w["precipitation_mm"].values, 30))
                    * (1 + m["wind_bonus_per_kmh"] * w["wind_speed_max_kmh"].values)
                    * np.where(w["date"].dt.dayofweek >= 5, m["weekend_multiplier"], 1.0))
    years = (w["date"] - w["date"].min()).dt.days.values / 365.25
    trend = 1 + 0.03 * years                         # mild growth in registered need

    at_risk = (demo.homeless_population + 0.10 * demo.elderly_population + 0.05 * demo.outdoor_workers
               + 0.03 * demo.low_income_households * s["avg_household_size"]).values
    zone_eff = rng.lognormal(0, 0.15, len(demo))

    mu_base = m["base_rate"] * np.outer(weather_mult * trend, at_risk * zone_eff)   # dates × zones
    out = pd.DataFrame({
        "zone_id": np.tile(demo.zone_id.values, len(w)),
        "date": np.repeat(w["date"].dt.strftime("%Y-%m-%d").values, len(demo)),
    })
    k = m["dispersion"]
    for item, wt in m["item_weights"].items():
        mu = (mu_base * wt).ravel()
        out[f"{item}_demand"] = rng.negative_binomial(k, k / (k + mu))
    out.insert(2, "season", winter_season(pd.to_datetime(out["date"])).values)
    out["data_type"] = "synthetic"
    return inject_quality_issues(cfg, out, rng)


def inject_quality_issues(cfg: dict, df: pd.DataFrame, rng) -> pd.DataFrame:
    """Add a small, configurable share of missing / duplicate / negative values."""
    q = cfg["synthetic"]["quality_issues"]
    df = df.copy()
    cols = [c for c in df.columns if c.endswith("_demand")]
    vals = df[cols].to_numpy(dtype=float, copy=True)
    n = vals.size
    miss = rng.choice(n, int(n * q["missing_rate"]), replace=False)
    vals.flat[miss] = np.nan
    neg_pool = np.setdiff1d(np.arange(n), miss)
    neg = rng.choice(neg_pool, int(n * q["negative_rate"]), replace=False)
    vals.flat[neg] = -np.abs(vals.flat[neg]) - 1
    df[cols] = vals
    dup = df.iloc[rng.choice(len(df), int(len(df) * q["duplicate_rate"]), replace=False)].copy()
    # Half are exact re-submissions, half conflict on value (same zone/date key, +1 unit).
    half = dup.index[: len(dup) // 2]
    dup.loc[half, cols] = dup.loc[half, cols] + 1
    df = pd.concat([df, dup], ignore_index=True)
    df = df.iloc[rng.permutation(len(df))].reset_index(drop=True)
    return df
