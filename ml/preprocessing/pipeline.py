"""End-to-end Part 1 pipeline: collect → generate → clean → engineer → merge → split → manifest."""
from __future__ import annotations

import json
import platform
from datetime import datetime, timezone

import geopandas as gpd
import numpy as np
import pandas as pd

from . import features as F
from . import synthetic as S
from .common import PROJECT_ROOT, data_path, logger, sha256_file
from .geo import save_geo
from .weather import clean_weather, save_weather

ID_COLS = ["zone_id", "date", "season", "split"]


# --------------------------------------------------------------------------- stages
def load_or_fetch_weather(cfg: dict, refresh: bool = False) -> pd.DataFrame:
    path = data_path(cfg, "raw", "weather_history.csv")
    if refresh or not path.exists():
        save_weather(cfg, refresh=refresh)
    return pd.read_csv(path)


def load_or_build_zones(cfg: dict, refresh: bool = False):
    zones, meta = save_geo(cfg, refresh=refresh)
    return zones, meta


def generate_synthetic(cfg: dict, zones, weather_clean: pd.DataFrame) -> dict[str, pd.DataFrame]:
    demo = S.generate_demographics(cfg, zones)
    centres = S.generate_donation_centres(cfg, zones, demo)
    shelters = S.generate_shelters(cfg, zones, demo)
    volunteers = S.generate_volunteers(cfg, zones, demo, centres)
    demand = S.generate_demand(cfg, demo, weather_clean)
    access = F.zone_access_features(cfg, zones, demo, centres, shelters)
    ratios = F.demographic_ratios(demo)
    demographics = demo.merge(ratios, on="zone_id").merge(
        access[["zone_id", "shelter_accessibility_score", "dist_nearest_shelter_km",
                "shelter_beds_within_radius"]], on="zone_id")
    return {"demographics": demographics, "resource_inventory": centres, "shelters": shelters,
            "volunteers": volunteers, "resource_demand": demand, "_access": access}


def write_synthetic(cfg: dict, data: dict) -> None:
    data["demographics"].to_csv(data_path(cfg, "processed", "demographics.csv"), index=False)
    data["resource_inventory"].to_csv(data_path(cfg, "processed", "resource_inventory.csv"), index=False)
    data["shelters"].to_csv(data_path(cfg, "processed", "shelters.csv"), index=False)
    data["volunteers"].to_csv(data_path(cfg, "processed", "volunteers.csv"), index=False)
    data["resource_demand"].to_csv(data_path(cfg, "synthetic", "resource_demand.csv"), index=False)


def clean_demand(demand: pd.DataFrame, valid_zones: set[str]) -> tuple[pd.DataFrame, dict]:
    rep = {"input_rows": len(demand)}
    d = demand.copy()
    d.columns = [c.strip().lower() for c in d.columns]
    d["zone_id"] = d["zone_id"].astype(str).str.strip().str.upper()
    d["date"] = pd.to_datetime(d["date"], errors="coerce")
    bad = d["date"].isna() | ~d["zone_id"].isin(valid_zones)
    rep["invalid_id_or_date_rows_dropped"] = int(bad.sum())
    d = d[~bad]
    n = len(d)
    d = d.drop_duplicates()
    rep["exact_duplicates_dropped"] = n - len(d)
    n = len(d)
    d = d.sort_values(["zone_id", "date"], kind="stable").drop_duplicates(["zone_id", "date"], keep="first")
    rep["key_duplicates_dropped"] = n - len(d)

    cols = [f"{i}_demand" for i in F.DEMAND_ITEMS]
    neg = d[cols] < 0
    rep["negative_values_nulled"] = int(neg.sum().sum())
    d[cols] = d[cols].mask(neg)
    miss = d[cols].isna()
    rep["missing_values_imputed"] = int(miss.sum().sum())
    d["target_imputed"] = miss.any(axis=1)
    d["season"] = F.season_of(d["date"]).values
    g = d.groupby(["zone_id", "season"], sort=False)
    for c in cols:
        d[c] = g[c].transform(lambda s: s.interpolate(limit_direction="both"))
        d[c] = d[c].round().astype(int)
    rep["output_rows"] = len(d)
    return d.reset_index(drop=True), rep


def build_master(cfg: dict, weather: pd.DataFrame, demand: pd.DataFrame, demographics: pd.DataFrame,
                 access: pd.DataFrame, zones) -> tuple[pd.DataFrame, dict]:
    # 1) Eligible dates: winter days after the per-season warm-up period.
    drop_n = cfg["splits"]["drop_first_days_per_season"]
    dates = pd.DataFrame({"date": np.sort(demand["date"].unique())})
    dates["season"] = F.season_of(dates["date"]).values
    dates["day_of_season"] = dates.groupby("season").cumcount() + 1
    eligible = dates[dates["day_of_season"] > drop_n]
    tr, va, te = F.chronological_split_dates(eligible["date"], cfg)
    train_end = pd.Timestamp(tr.max())

    # 2) Features.
    wf = F.weather_features(cfg, weather, train_end)
    beds_nearby = access.set_index("zone_id")["shelter_beds_within_radius"].clip(lower=1)
    dl = F.demand_lag_features(demand, beds_nearby)

    static_cols = ["zone_id", "population", "area_km2", "population_density_per_km2", "elderly_ratio",
                   "homeless_ratio", "low_income_household_ratio", "outdoor_worker_ratio"]
    static = demographics[static_cols].merge(
        access.drop(columns=["shelter_beds_within_radius"]).rename(
            columns={"dist_nearest_shelter_km": "dist_nearest_shelter_km"}), on="zone_id")
    static = static.merge(demographics[["zone_id", "shelter_beds_within_radius"]], on="zone_id")
    static = static.merge(zones[["zone_id", "centroid_lat", "centroid_lon", "road_density_km_per_km2"]], on="zone_id")

    m = dl.merge(dates[["date", "day_of_season"]], on="date", how="left")
    m = m[m["date"].isin(eligible["date"])]
    m = m.merge(wf, on="date", how="left").merge(static, on="zone_id", how="left")
    m["day_of_week"] = m["date"].dt.dayofweek
    m["is_weekend"] = (m["day_of_week"] >= 5).astype(int)
    m["month"] = m["date"].dt.month
    for item in F.DEMAND_ITEMS:
        m[f"target_{item}"] = m[f"{item}_demand"]
    m = m.drop(columns=[f"{i}_demand" for i in F.DEMAND_ITEMS] + ["data_type"], errors="ignore")
    m["split"] = np.select([m["date"].isin(tr), m["date"].isin(va)], ["train", "validation"], "test")
    m["date"] = m["date"].dt.strftime("%Y-%m-%d")

    feature_cols = [c for c in m.columns if c not in ID_COLS + F.TARGET_COLS + ["target_imputed"]]
    m = m[ID_COLS + feature_cols + F.TARGET_COLS + ["target_imputed"]]
    m = m.sort_values(["date", "zone_id"]).reset_index(drop=True)

    info = {
        "train_end_date": str(train_end.date()),
        "split_date_ranges": {k: [str(pd.Timestamp(v.min()).date()), str(pd.Timestamp(v.max()).date()), int(len(v))]
                              for k, v in {"train": tr, "validation": va, "test": te}.items()},
        "feature_columns": feature_cols, "target_columns": F.TARGET_COLS,
    }
    return m, info


def column_provenance(columns: list[str]) -> dict[str, str]:
    prov = {}
    real_w = ("temp_", "apparent_", "humidity", "wind_", "precipitation", "cloud_", "diurnal",
              "consecutive_cold", "cold_days", "tmin_anomaly")
    for c in columns:
        if c in ("zone_id", "split", "season"):
            prov[c] = "identifier"
        elif c in ("date", "day_of_week", "is_weekend", "month", "day_of_season"):
            prov[c] = "calendar"
        elif c.startswith(real_w):
            prov[c] = "real (Open-Meteo ERA5 reanalysis), lagged/derived"
        elif c in ("area_km2", "centroid_lat", "centroid_lon"):
            prov[c] = "derived (demo grid geometry)"
        elif c == "road_density_km_per_km2":
            prov[c] = "real-derived (OpenStreetMap roads)"
        elif c == "population" or c == "population_density_per_km2":
            prov[c] = "estimated (city total allocated to zones)"
        elif c.startswith("target_") or c.endswith(("_lag1", "_lag7", "_roll7_mean")):
            prov[c] = "synthetic (demand generator)"
        else:
            prov[c] = "synthetic / derived from synthetic"
    return prov


def write_manifest(cfg: dict, reports: dict, master_info: dict, osm_meta: dict, master_cols: list[str]) -> None:
    files = {
        "data/raw/weather_history.csv": ("real", "Open-Meteo Historical Weather API (ERA5/ERA5-Land reanalysis)"),
        "data/processed/zones.geojson": ("derived", "Demo grid; road metrics & locality labels from OpenStreetMap"),
        "data/processed/road_network.geojson": ("real", "OpenStreetMap via Overpass API (ODbL)"),
        "data/raw/osm_prayagraj_overpass.json": ("real", "OpenStreetMap via Overpass API (ODbL)"),
        "data/processed/demographics.csv": ("estimated + synthetic", "Population estimated; other attributes synthetic"),
        "data/processed/resource_inventory.csv": ("synthetic", "generate_synthetic_data (seeded)"),
        "data/processed/shelters.csv": ("synthetic", "generate_synthetic_data (seeded)"),
        "data/processed/volunteers.csv": ("synthetic", "generate_synthetic_data (seeded)"),
        "data/synthetic/resource_demand.csv": ("synthetic", "Demand generator driven by real weather + synthetic demographics"),
        "data/processed/wintergrid_master.csv": ("mixed", "Merged features; see column_provenance"),
        "data/processed/train.csv": ("mixed", "Chronological split of master"),
        "data/processed/validation.csv": ("mixed", "Chronological split of master"),
        "data/processed/test.csv": ("mixed", "Chronological split of master"),
    }
    entries = []
    for rel, (dtype, src) in files.items():
        p = PROJECT_ROOT / rel
        if not p.exists():
            entries.append({"path": rel, "exists": False, "data_type": dtype, "source": src})
            continue
        e = {"path": rel, "exists": True, "data_type": dtype, "source": src,
             "bytes": p.stat().st_size, "sha256": sha256_file(p)}
        if p.suffix == ".csv":
            df = pd.read_csv(p, nrows=None, low_memory=False)
            e["rows"], e["columns"] = int(len(df)), int(df.shape[1])
        elif p.suffix == ".geojson":
            g = gpd.read_file(p)
            e["rows"], e["columns"] = int(len(g)), int(g.shape[1])
        entries.append(e)
    manifest = {
        "project": "WinterGrid", "part": 1,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "random_seed": cfg["project"]["random_seed"],
        "config_file": "configs/data_config.yaml",
        "python": platform.python_version(),
        "city": {k: cfg["city"][k] for k in ("name", "latitude", "longitude", "bbox", "population_estimate")},
        "osm": osm_meta,
        "leakage_policy": ("Features for date t use data up to t-1 only (weather lag/rolling windows shifted by 1; "
                           "demand lags within zone-season). Anomaly climatology fitted on train dates only. "
                           "Same-day demand appears only in target_* columns."),
        "files": entries,
        "cleaning_reports": reports,
        "master": master_info,
        "column_provenance": column_provenance(master_cols),
    }
    out = data_path(cfg, "processed", "data_manifest.json")
    out.write_text(json.dumps(manifest, indent=2, default=str))
    logger.info("wrote %s", out)


# --------------------------------------------------------------------------- run
def run(cfg: dict, refresh: bool = False) -> dict:
    logger.info("== 1/6 weather")
    weather_raw = load_or_fetch_weather(cfg, refresh=refresh)
    weather, w_rep = clean_weather(weather_raw)
    logger.info("weather cleaning: %s", w_rep)

    logger.info("== 2/6 zones (OpenStreetMap)")
    zones, osm_meta = load_or_build_zones(cfg, refresh=refresh)

    logger.info("== 3/6 synthetic datasets (seed=%s)", cfg["project"]["random_seed"])
    data = generate_synthetic(cfg, zones, weather)
    write_synthetic(cfg, data)

    logger.info("== 4/6 clean demand")
    raw_demand = pd.read_csv(data_path(cfg, "synthetic", "resource_demand.csv"))
    demand, d_rep = clean_demand(raw_demand, set(zones.zone_id))
    logger.info("demand cleaning: %s", d_rep)

    logger.info("== 5/6 features + master")
    master, info = build_master(cfg, weather, demand, data["demographics"], data["_access"], zones)
    out = data_path(cfg, "processed")
    master.to_csv(out / "wintergrid_master.csv", index=False)
    for name in ("train", "validation", "test"):
        master[master.split == name].to_csv(out / f"{name}.csv", index=False)
    logger.info("master %s; splits %s", master.shape, master.split.value_counts().to_dict())

    logger.info("== 6/6 manifest")
    write_manifest(cfg, {"weather": w_rep, "demand": d_rep}, info, osm_meta, list(master.columns))
    return {"master": master, "info": info}
