"""Validation tests for WinterGrid Part 1 outputs.

Run after the pipeline:  pytest -q tests/test_data_validation.py
"""
import json
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ml.preprocessing.common import haversine_km, load_config  # noqa: E402
from ml.preprocessing.features import DEMAND_ITEMS, TARGET_COLS  # noqa: E402
from ml.preprocessing.pipeline import clean_demand  # noqa: E402

CFG = load_config()
BBOX = CFG["city"]["bbox"]
REQUIRED = [
    "data/raw/weather_history.csv", "data/processed/zones.geojson", "data/processed/demographics.csv",
    "data/processed/resource_inventory.csv", "data/processed/shelters.csv", "data/processed/volunteers.csv",
    "data/synthetic/resource_demand.csv", "data/processed/wintergrid_master.csv",
    "data/processed/train.csv", "data/processed/validation.csv", "data/processed/test.csv",
    "data/processed/data_manifest.json",
]


def _csv(rel):
    return pd.read_csv(ROOT / rel)


@pytest.fixture(scope="module")
def zones():
    return gpd.read_file(ROOT / "data/processed/zones.geojson")


@pytest.fixture(scope="module")
def weather():
    return _csv("data/raw/weather_history.csv")


@pytest.fixture(scope="module")
def demo():
    return _csv("data/processed/demographics.csv")


@pytest.fixture(scope="module")
def master():
    return _csv("data/processed/wintergrid_master.csv")


@pytest.fixture(scope="module")
def manifest():
    return json.loads((ROOT / "data/processed/data_manifest.json").read_text())


def in_bbox(lat, lon):
    return lat.between(BBOX["south"], BBOX["north"]) & lon.between(BBOX["west"], BBOX["east"])


# ----------------------------------------------------------------------------- files
@pytest.mark.parametrize("rel", REQUIRED)
def test_required_file_exists_and_nonempty(rel):
    p = ROOT / rel
    assert p.exists(), rel
    assert p.stat().st_size > 0, rel


# ----------------------------------------------------------------------------- weather
def test_weather_covers_five_winters(weather):
    d = pd.to_datetime(weather["date"])
    winter = d[d.dt.month.isin([11, 12, 1, 2])]
    seasons = set(np.where(winter.dt.month >= 11, winter.dt.year, winter.dt.year - 1))
    full = [s for s in seasons if ((winter >= f"{s}-11-01") & (winter <= f"{s + 1}-02-28")).sum() >= 115]
    assert len(full) >= 5


def test_weather_quality(weather):
    assert weather["date"].is_unique
    req = ["temp_min_c", "temp_max_c", "temp_mean_c", "apparent_temp_mean_c", "humidity_mean_pct",
           "wind_speed_max_kmh", "precipitation_mm", "cloud_cover_mean_pct"]
    assert set(req) <= set(weather.columns)
    assert weather[req].isna().mean().max() < 0.01
    assert (weather["temp_min_c"] <= weather["temp_max_c"] + 1e-9).all()
    assert weather["humidity_mean_pct"].between(0, 100).all()
    assert (weather["precipitation_mm"] >= 0).all()
    assert (weather["data_type"] == "real").all()


# ----------------------------------------------------------------------------- geo
def test_zones(zones):
    assert len(zones) >= 30
    assert zones["zone_id"].is_unique
    assert zones.crs.to_epsg() == 4326
    assert zones.geometry.is_valid.all()
    assert in_bbox(zones["centroid_lat"], zones["centroid_lon"]).all()
    assert (zones["area_km2"] > 0).all()
    assert zones["zone_name"].str.contains("demo grid").all(), "zones must be labelled as demonstration zones"


# ----------------------------------------------------------------------------- demographics
def test_demographic_constraints(demo, zones):
    assert set(demo["zone_id"]) == set(zones["zone_id"])
    assert (demo["population"] > 0).all()
    for c in ["elderly_population", "homeless_population", "outdoor_workers"]:
        assert (demo[c] >= 0).all() and (demo[c] <= demo["population"]).all(), c
    assert (demo["low_income_households"] <= demo["households"]).all()
    for c in ["elderly_ratio", "homeless_ratio", "low_income_household_ratio", "outdoor_worker_ratio",
              "shelter_accessibility_score"]:
        assert demo[c].between(0, 1).all(), c
    assert np.allclose(demo["population_density_per_km2"], demo["population"] / demo["area_km2"], rtol=1e-3)
    assert abs(demo["population"].sum() - CFG["city"]["population_estimate"]) / CFG["city"]["population_estimate"] < 0.01


# ----------------------------------------------------------------------------- operational
def test_resource_inventory(zones):
    df = _csv("data/processed/resource_inventory.csv")
    assert len(df) >= 10 and df["centre_id"].is_unique
    assert set(df["zone_id"]) <= set(zones["zone_id"])
    assert in_bbox(df["latitude"], df["longitude"]).all()
    stock = ["blankets_stock", "food_packages_stock", "warm_clothing_stock"]
    assert (df[stock + ["vehicle_capacity_units"]] >= 0).all().all()
    assert (df[stock].sum(axis=1) == df["available_stock_total"]).all()


def test_shelters(zones):
    df = _csv("data/processed/shelters.csv")
    assert df["shelter_id"].is_unique and set(df["zone_id"]) <= set(zones["zone_id"])
    assert in_bbox(df["latitude"], df["longitude"]).all()
    assert (df["capacity_beds"] > 0).all()
    assert (df["current_occupancy"] <= df["capacity_beds"]).all()
    assert df["occupancy_rate"].between(0, 1).all()


def test_volunteers(zones):
    df = _csv("data/processed/volunteers.csv")
    centres = set(_csv("data/processed/resource_inventory.csv")["centre_id"])
    assert df["volunteer_id"].is_unique and set(df["home_zone_id"]) <= set(zones["zone_id"])
    assert in_bbox(df["latitude"], df["longitude"]).all()
    assert set(df["assignment_status"]) <= {"available", "assigned", "inactive"}
    assigned = df[df["assignment_status"] == "assigned"]
    assert assigned["assigned_centre_id"].isin(centres).all()
    assert df.loc[df["assignment_status"] != "assigned", "assigned_centre_id"].isna().all()


# ----------------------------------------------------------------------------- demand cleaning
def test_raw_demand_cleaning_removes_issues(zones):
    raw = _csv("data/synthetic/resource_demand.csv")
    clean, rep = clean_demand(raw, set(zones["zone_id"]))
    cols = [f"{i}_demand" for i in DEMAND_ITEMS]
    assert not clean.duplicated(["zone_id", "date"]).any()
    assert clean[cols].notna().all().all() and (clean[cols] >= 0).all().all()
    assert rep["exact_duplicates_dropped"] + rep["key_duplicates_dropped"] > 0
    assert rep["negative_values_nulled"] > 0 and rep["missing_values_imputed"] > 0


# ----------------------------------------------------------------------------- master & splits
def test_master_integrity(master, zones):
    assert not master.duplicated(["zone_id", "date"]).any()
    assert set(master["zone_id"]) == set(zones["zone_id"])
    assert master.drop(columns=["shelter_occupancy_pressure_lag1"], errors="ignore").isna().sum().sum() == 0
    assert (master[TARGET_COLS] >= 0).all().all()
    assert pd.to_datetime(master["date"]).dt.month.isin(CFG["weather"]["winter_months"]).all()


def test_no_same_day_weather_or_demand_features(master):
    forbidden = {"temp_min_c", "temp_max_c", "temp_mean_c", "apparent_temp_mean_c", "precipitation_mm",
                 "blankets_demand", "food_packages_demand", "warm_clothing_demand", "shelter_beds_demand"}
    assert not forbidden & set(master.columns)


def test_weather_features_use_only_past(master, weather):
    w = weather.assign(date=pd.to_datetime(weather["date"])).set_index("date").sort_index()
    sample = master.drop_duplicates("date").sample(40, random_state=0)
    for _, r in sample.iterrows():
        t = pd.Timestamp(r["date"])
        prev = w.loc[t - pd.Timedelta(days=1)]
        assert r["temp_min_c_lag1"] == pytest.approx(prev["temp_min_c"], abs=1e-3)
        win = w.loc[t - pd.Timedelta(days=7): t - pd.Timedelta(days=1), "temp_mean_c"]
        assert len(win) == 7
        assert r["temp_mean_roll7_c"] == pytest.approx(win.mean(), abs=1e-3)


def test_demand_lags_use_only_past(master):
    m = master.assign(date=pd.to_datetime(master["date"])).set_index(["zone_id", "date"])
    sample = master.sample(200, random_state=1)
    checked = 0
    for _, r in sample.iterrows():
        key = (r["zone_id"], pd.Timestamp(r["date"]) - pd.Timedelta(days=1))
        if key in m.index:
            assert r["blankets_lag1"] == m.loc[key, "target_blankets"]
            checked += 1
    assert checked > 100
    # lag-1 must not simply equal the same-day target everywhere (would indicate leakage)
    assert (master["blankets_lag1"] != master["target_blankets"]).mean() > 0.5


def test_chronological_splits(master):
    tr, va, te = (_csv(f"data/processed/{s}.csv") for s in ("train", "validation", "test"))
    assert len(tr) + len(va) + len(te) == len(master)
    assert tr["date"].max() < va["date"].min() and va["date"].max() < te["date"].min()
    n = len(master)
    for df, frac in [(tr, 0.70), (va, 0.15), (te, 0.15)]:
        assert abs(len(df) / n - frac) < 0.01
    for df in (tr, va, te):   # all zones of each date stay together
        assert (df.groupby("date")["zone_id"].nunique() == master["zone_id"].nunique()).all()


def test_manifest(manifest, master):
    assert manifest["random_seed"] == 42
    paths = {f["path"]: f for f in manifest["files"]}
    for rel in REQUIRED[:-1]:
        assert paths[rel]["exists"] and paths[rel]["data_type"], rel
    assert set(manifest["column_provenance"]) == set(master.columns)
    assert manifest["files"][0]["data_type"] == "real"


def test_haversine_sanity():
    # Prayagraj → Varanasi is roughly 120 km great-circle
    assert 110 < haversine_km(25.4358, 81.8463, 25.3176, 82.9739) < 125
