"""Tests for the WinterGrid Part 3 forecasting engine.

Requires Part 1–2 outputs and Part 3 artifacts:
    python scripts/train_forecasting.py && python scripts/generate_forecasts.py
"""
import copy
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ml.forecasting import ForecastEngine  # noqa: E402
from ml.forecasting import shortages as SH  # noqa: E402
from ml.forecasting import uncertainty as U  # noqa: E402
from ml.forecasting.dataset import RESOURCES, load_fcfg  # noqa: E402
from ml.forecasting.features import build_samples, model_features  # noqa: E402
from ml.forecasting.scenarios import validate as validate_scenario  # noqa: E402
from ml.forecasting.weather_adapter import (OpenMeteoForecastAdapter, WeatherForecastError,  # noqa: E402
                                            offline_scenario, validate_table)

OUT = ROOT / "data/processed/forecasting"
FCFG = load_fcfg()


@pytest.fixture(scope="module")
def engine():
    return ForecastEngine.load()


@pytest.fixture(scope="module")
def samples(engine):
    inp = engine.inputs
    return build_samples(inp, engine.static, inp.issuance_positions(), [1, 2, 3], "simulated_forecast", engine.noise)


@pytest.fixture(scope="module")
def demo(engine):
    return engine._forecast_df(None, (24, 48, 72))[0]


# ----------------------------------------------------------------------------- target alignment & leakage
def test_target_dates_match_horizon(samples):
    assert ((samples.target_date - samples.issuance_date).dt.days == samples.horizon).all()


def test_targets_never_cross_split_or_season(engine, samples):
    inp = engine.inputs
    pos = samples.target_date.map(inp.date_pos).to_numpy()
    assert (inp.split[pos] == samples.split.to_numpy()).all()
    assert (inp.season[pos] == samples.season.to_numpy()).all()


def test_lags_do_not_bridge_seasons(engine, samples):
    """Every non-null lag must fall in the issuance date's own season."""
    inp = engine.inputs
    for k, off in [(1, 0), (2, 1), (3, 2), (7, 6), (14, 13)]:
        col = samples[f"blankets__lag{k}"]
        lag_dates = samples.issuance_date - pd.Timedelta(days=off)
        same = inp.season[lag_dates.map(inp.date_pos).to_numpy()] == samples.season.to_numpy()
        assert col[~same].isna().all(), f"lag{k} bridges a season gap"
    # Seasonal naive (target-7) stays within the season as well.
    assert samples["blankets__seasonal_naive"].notna().mean() > 0.95


def test_no_future_demand_leakage(engine, samples):
    """Demand features equal recomputation from data on or before t0 only."""
    inp = engine.inputs
    row = samples.sample(200, random_state=0)
    zpos = {z: i for i, z in enumerate(inp.zone_ids)}
    for _, x in row.iterrows():
        i0 = inp.date_pos[x.issuance_date]
        hist = inp.panel["food_packages"][zpos[x.zone_id], i0 - 6:i0 + 1]
        assert x["food_packages__lag1"] == hist[-1]
        assert np.isclose(x["food_packages__roll7_mean"], hist.mean())
        assert x["target_food_packages"] == inp.panel["food_packages"][zpos[x.zone_id], i0 + x.horizon]


def test_future_demand_change_does_not_alter_features(engine):
    inp = engine.inputs
    i0 = np.array([inp.date_pos[pd.Timestamp(FCFG["demo"]["issuance_date"])]])
    a = build_samples(inp, engine.static, i0, [1, 2, 3], "persistence", engine.noise)
    panel = {r: v.copy() for r, v in inp.panel.items()}
    for r in RESOURCES:
        panel[r][:, i0[0] + 1:] *= 10                              # corrupt the future
    b = build_samples(inp, engine.static, i0, [1, 2, 3], "persistence", engine.noise, panel=panel)
    feats = sorted(set(sum((model_features(r) for r in RESOURCES), [])))
    pd.testing.assert_frame_equal(a[feats], b[feats])


def test_observed_weather_features_use_only_issuance_day_or_earlier(engine):
    inp = engine.inputs
    d = pd.Timestamp(FCFG["demo"]["issuance_date"])
    i0 = np.array([inp.date_pos[d]])
    a = build_samples(inp, engine.static, i0, [1], "persistence", engine.noise)
    w = inp.weather.copy()
    w.loc[w.date > d, ["temp_min_c", "temp_max_c", "temp_mean_c", "apparent_temp_mean_c"]] -= 15
    b = build_samples(inp, engine.static, i0, [1], "persistence", engine.noise, weather=w)
    obs = [c for c in a.columns if c.startswith("obs_") or c.startswith("wvi_")]
    pd.testing.assert_frame_equal(a[obs], b[obs])
    assert (a.fc_temp_min_c == b.fc_temp_min_c).all()              # persistence: no future info


def test_training_only_preprocessing():
    meta = json.loads((ROOT / FCFG["paths"]["artifacts"] / "metadata.json").read_text())
    assert meta["train_period"][1] < meta["calibration_period"][0] < meta["test_period"][0]
    cal = json.loads((ROOT / FCFG["paths"]["artifacts"] / "calibration.json").read_text())
    assert cal["calibration_period"] == "validation"
    schema = json.loads((ROOT / FCFG["paths"]["artifacts"] / "feature_schema.json").read_text())
    assert schema["ood_ranges"]
    lo, hi = schema["ood_ranges"]["obs_temp_min_c"]
    assert -5 < lo < hi < 30


def test_operational_metrics_exclude_oracle_weather():
    m = json.loads((OUT / "evaluation_metrics.json").read_text())
    assert FCFG["operational_weather_mode"] != "oracle"
    assert "oracle" in m["weather_modes"] and "NOT available operationally" in m["weather_modes"]["note"]


# ----------------------------------------------------------------------------- predictions
def test_predictions_finite_nonnegative_and_ordered(demo):
    for c in ("point", "lower", "median", "upper"):
        assert np.isfinite(demo[c]).all() and (demo[c] >= 0).all()
    assert (demo.lower <= demo.point + 1e-9).all() and (demo.point <= demo.upper + 1e-9).all()
    assert (demo.lower <= demo["median"] + 1e-9).all() and (demo["median"] <= demo.upper + 1e-9).all()


def test_all_resources_and_horizons(demo):
    assert set(demo.resource) == set(RESOURCES)
    assert set(demo.horizon_hours) == {24, 48, 72}
    assert len(demo) == 30 * 3 * 4


def test_invalid_inputs_raise(engine):
    with pytest.raises(ValueError):
        engine.forecast_zone("Z99", 24)
    with pytest.raises(ValueError):
        engine.forecast_zone("Z01", 36)
    with pytest.raises(ValueError):
        engine.forecast_all_zones(resources=["firewood"])
    with pytest.raises(ValueError):
        engine.forecast_all_zones(issuance_date="12/01/2026")
    with pytest.raises(KeyError):
        engine.forecast_all_zones(issuance_date="2027-01-10")      # no observed weather


def test_unseen_future_date_with_provided_forecast(engine):
    """A date beyond the dataset: provided weather forecast + no-history fallback."""
    fc = offline_scenario(pd.Timestamp("2026-12-20"), {"temp_min_c": 6.0, "temp_max_c": 18.0, "temp_mean_c": 12.0,
                                                       "apparent_temp_mean_c": 10.0, "humidity_mean_pct": 80.0,
                                                       "wind_speed_max_kmh": 10.0, "precipitation_mm": 0.0})
    w = engine.inputs.weather
    ext = pd.concat([w, pd.DataFrame([{"date": d, **{c: fc.table.iloc[0][c] for c in fc.table.columns if c != "date"}}
                                       for d in pd.date_range(w.date.max() + pd.Timedelta(days=1), "2026-12-23")])],
                    ignore_index=True)
    ext = ext.ffill()
    df, _ = engine._forecast_df("2026-12-20", (24, 48, 72), weather=ext, weather_forecast=fc.table)
    assert len(df) == 360 and (~df.history_available).all()
    assert all(any("fallback" in w for w in ws) for ws in df.warnings)
    assert (df.point >= 0).all()


def test_missing_weather_triggers_documented_fallback(engine):
    w = engine.inputs.weather.copy()
    d = pd.Timestamp(FCFG["demo"]["issuance_date"])
    w.loc[w.date.between(d - pd.Timedelta(days=1), d + pd.Timedelta(days=3)), "humidity_mean_pct"] = np.nan
    df, _ = engine._forecast_df(None, (24,), weather=w, weather_mode="persistence")
    assert all(any("imputed" in s for s in ws) for ws in df.warnings)
    assert np.isfinite(df.point).all()


def test_reproducible_predictions(engine, demo):
    again = engine._forecast_df(None, (24, 48, 72))[0]
    pd.testing.assert_frame_equal(demo.drop(columns="warnings"), again.drop(columns="warnings"))


def test_model_serialization_roundtrip(engine, demo):
    e2 = ForecastEngine.load()
    d2 = e2._forecast_df(None, (24, 48, 72))[0]
    assert np.allclose(demo.point, d2.point)
    assert e2.version == engine.version and "+" in engine.version


# ----------------------------------------------------------------------------- shortages
def _toy():
    zones = pd.DataFrame({"zone_id": ["A", "B", "C"], "centroid_lat": [25.40, 25.41, 25.90],
                          "centroid_lon": [81.80, 81.81, 81.80]})
    fc = pd.DataFrame([{"zone_id": z, "resource": r, "horizon": h, "point": p, "lower": p * .5, "upper": p * 1.5}
                       for z, p in [("A", 10.0), ("B", 30.0), ("C", 5.0)] for r in RESOURCES for h in (1, 2, 3)])
    snap = {"sites": [{"site_id": "S1", "latitude": 25.405, "longitude": 81.805,
                       "stock": {"blankets": 100.0, "shelter_beds": 20.0}, "reserved": {"blankets": 20.0}}], "incoming": []}
    return zones, fc, snap


def test_inventory_not_double_counted():
    zones, fc, snap = _toy()
    sh = SH.assess(fc, snap, zones, FCFG, [3])
    b = sh[sh.resource == "blankets"]
    assert np.isclose(b.accessible_supply.sum(), 100 - 20)        # stock minus reserved, assigned exactly once
    assert np.isclose(sh[sh.resource == "shelter_beds"].accessible_supply.sum(), 20)
    # Zone C is outside the radius → gets nothing from S1.
    assert b.set_index("zone_id").accessible_supply["C"] == 0


def test_shortage_math_and_occupancy_peak():
    zones, fc, snap = _toy()
    sh = SH.assess(fc, snap, zones, FCFG, [3]).set_index(["zone_id", "resource"])
    a_bl = sh.loc[("A", "blankets")]
    assert a_bl.demand_central == 30                               # durable item: summed over 3 days
    assert sh.loc[("A", "shelter_beds")].demand_central == 10      # occupancy: peak, never summed
    assert np.isclose(a_bl.unmet_demand, max(0, a_bl.demand_central - a_bl.accessible_supply))
    assert np.isclose(a_bl.unmet_demand_conservative, max(0, a_bl.demand_upper - a_bl.accessible_supply))
    assert np.isclose(a_bl.accessible_supply, 80 * 30 / (30 + 90))  # proportional to central demand
    c = sh.loc[("C", "blankets")]
    assert c.shortage_category == "critical_shortage" and c.coverage_pct == 0
    assert SH.categorize(100, 50, 90, .6) == "adequately_supplied"
    assert SH.categorize(60, 50, 90, .6) == "potential_shortage"
    assert SH.categorize(35, 50, 90, .6) == "high_shortage"
    assert SH.categorize(10, 50, 90, .6) == "critical_shortage"


def test_invalid_snapshot_rejected():
    zones, fc, snap = _toy()
    bad = copy.deepcopy(snap)
    bad["sites"][0]["stock"]["blankets"] = -5
    with pytest.raises(ValueError):
        SH.assess(fc, bad, zones, FCFG, [1])
    with pytest.raises(ValueError):
        SH.validate_snapshot({"foo": 1})


# ----------------------------------------------------------------------------- scenarios
def test_scenario_does_not_mutate_baseline(engine, demo):
    w0 = engine.inputs.weather.copy()
    p0 = {r: v.copy() for r, v in engine.inputs.panel.items()}
    sc = {"temperature_delta_c": -6, "duration_days": 5, "inventory_factor": 0.5}
    scc = copy.deepcopy(sc)
    engine.simulate_scenario(sc)
    pd.testing.assert_frame_equal(w0, engine.inputs.weather)
    assert all(np.array_equal(p0[r], engine.inputs.panel[r], equal_nan=True) for r in RESOURCES)
    assert sc == scc
    again = engine._forecast_df(None, (24, 48, 72))[0]
    assert np.allclose(demo.point, again.point)


def test_cold_scenario_propagates_and_raises_demand(engine):
    res = engine.simulate_scenario({"id": "t", "temperature_delta_c": -6, "duration_days": 5})
    f = res["_frames"]
    assert (f["forecast"].point.sum() > f["baseline_forecast"].point.sum())
    cd = res["summary"]["city_demand"]
    assert all(cd[f"{r}|72h"]["change_pct"] > 0 for r in RESOURCES)


def test_scenario_changes_dependent_weather_features(engine):
    from ml.forecasting.scenarios import modified_weather
    d = pd.Timestamp(FCFG["demo"]["issuance_date"])
    w = modified_weather(engine.inputs.weather, d, validate_scenario({"temperature_delta_c": -4, "duration_days": 3}), -0.194)
    i0 = np.array([engine.inputs.date_pos[d]])
    a = build_samples(engine.inputs, engine.static, i0, [1], "simulated_forecast", engine.noise)
    b = build_samples(engine.inputs, engine.static, i0, [1], "simulated_forecast", engine.noise, weather=w)
    assert np.allclose(b.obs_temp_min_c, a.obs_temp_min_c - 4)
    assert np.allclose(b.fc_temp_min_c, a.fc_temp_min_c - 4)
    assert (b.obs_temp_mean_roll7_c < a.obs_temp_mean_roll7_c).all()
    assert (b.obs_consecutive_cold_days >= a.obs_consecutive_cold_days).all()
    assert (b.wvi_environmental >= a.wvi_environmental - 1e-9).all()


def test_donations_affect_supply_not_need(engine):
    base = {"id": "a", "temperature_delta_c": -6, "duration_days": 5}
    don = {**base, "id": "b", "additional_inventory": {"blankets": 3000}}
    a, b = engine.simulate_scenario(base), engine.simulate_scenario(don)
    assert np.allclose(a["_frames"]["forecast"].point, b["_frames"]["forecast"].point)
    sa, sb = a["_frames"]["shortages"], b["_frames"]["shortages"]
    bl = lambda s: s[(s.resource == "blankets") & (s.horizon_days == 3)]  # noqa: E731
    assert np.isclose(bl(sb).accessible_supply.sum() - bl(sa).accessible_supply.sum(), 3000)
    assert bl(sb).unmet_demand.sum() <= bl(sa).unmet_demand.sum()


def test_scenario_validation():
    with pytest.raises(ValueError):
        validate_scenario({"temperature_delta_c": -40})
    with pytest.raises(ValueError):
        validate_scenario({"snowfall": 3})
    with pytest.raises(ValueError):
        validate_scenario({"additional_inventory": {"blankets": -1}})


# ----------------------------------------------------------------------------- outputs & schemas
def test_json_schemas_consistent(engine):
    a = engine.forecast_all_zones()
    z = engine.forecast_zone("Z09", 48)
    b = engine.forecast_batch([{"zone_id": "Z09", "horizon": 48}, {"zone_id": "Z01", "horizon": 24}])
    s = engine.estimate_shortages()
    e = engine.explain_forecast("Z09", 48, "blankets")
    for res in (a, z, b, s, e):
        json.dumps(res)
        assert res["meta"]["model_version"] == engine.version and res["meta"]["data_status"] == "simulation_based"
    keys = set(a["forecasts"][0])
    assert all(set(r) == keys for r in a["forecasts"] + z["forecasts"] + b["forecasts"])
    zb = [r for r in b["forecasts"] if r["zone_id"] == "Z09"][0]
    za = [r for r in a["forecasts"] if r["zone_id"] == "Z09" and r["horizon_hours"] == 48 and r["resource"] == zb["resource"]][0]
    assert zb["point"] == za["point"]                              # batch == individual
    for k in ("issuance_timestamp", "target_date", "horizon_hours", "lower", "upper", "unit", "wvi_score"):
        assert k in keys
    assert e["group_contributions"] and e["explanation"]


def test_geojson_valid(engine):
    import geopandas as gpd
    g = gpd.read_file(OUT / "demand_forecast_map.geojson")
    assert len(g) == 30 and g.geometry.is_valid.all()
    assert g.crs.to_epsg() == 4326
    for c in ("blankets_24h", "shelter_beds_72h_upper", "blankets_72h_shortage", "wvi_score", "scenario_id",
              "model_version", "official_boundary"):
        assert c in g.columns
    assert (g.official_boundary == 0).all()
    zones = gpd.read_file(ROOT / "data/processed/zones.geojson").set_index("zone_id")
    assert g.set_index("zone_id").geometry.geom_equals_exact(zones.geometry.loc[g.zone_id], 1e-9).all()


def test_output_files_exist():
    for f in ["forecasts.csv", "shortage_projections.csv", "forecast_intervals.csv", "scenario_results.csv",
              "evaluation_metrics.json", "baseline_comparison.csv", "feature_ablation.csv", "demand_forecast_map.geojson"]:
        assert (OUT / f).stat().st_size > 0, f


def test_interval_calibration_helpers():
    rng = np.random.default_rng(0)
    p = rng.uniform(1, 100, 5000)
    y = p * (1 + 0.3 * rng.standard_normal(5000))
    df = pd.DataFrame({"y": y, "p": p, "horizon": 1})
    cal = U.calibrate(df, "y", "p", [0.1, 0.5, 0.9], power=1.0)
    iv = U.intervals(p, np.ones(5000, int), cal, [0.1, 0.5, 0.9])
    assert 0.77 < U.coverage(y, iv["lower"], iv["upper"])["coverage"] < 0.83


# ----------------------------------------------------------------------------- external API
class _FailSession:
    def get(self, *a, **k):
        raise requests.ConnectionError("network down")


def test_weather_api_failure_handled(tmp_path, engine):
    ad = OpenMeteoForecastAdapter(FCFG | {"weather_api": {**FCFG["weather_api"], "max_retries": 1}}, 25.4, 81.8,
                                  cache_dir=tmp_path, session=_FailSession())
    with pytest.raises(WeatherForecastError):
        ad.fetch(use_cache=False)
    res = engine.forecast_live(use_network=True, adapter=ad)        # falls back to labelled offline scenario
    assert res["meta"]["weather"]["source"] == "offline_scenario"
    assert all(any("HYPOTHETICAL" in w for w in r["warnings"]) for r in res["forecasts"])


def test_weather_table_validation():
    with pytest.raises(WeatherForecastError):
        validate_table(pd.DataFrame({"date": ["2026-01-01"], "humidity_mean_pct": [140]}))
