"""End-to-end Part 3 pipeline: train/evaluate → write metrics; generate forecasts, shortages, scenarios, GeoJSON."""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path

import numpy as np
import pandas as pd

from ml.preprocessing.common import PROJECT_ROOT

from .dataset import load_fcfg
from .training import out_dir, robustness, run_training

log = logging.getLogger("wintergrid.forecasting")


def _clean(o):
    if isinstance(o, dict):
        return {str(k): _clean(v) for k, v in o.items() if not str(k).startswith("_")}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if isinstance(o, (np.floating, float)):
        return None if not np.isfinite(o) else round(float(o), 5)
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, (pd.Timestamp,)):
        return str(o.date())
    return o


def train_and_evaluate(fcfg: dict | None = None) -> dict:
    fcfg = fcfg or load_fcfg()
    od = out_dir(fcfg, "outputs")
    T = run_training(fcfg)
    t = time.perf_counter()
    T["report"]["robustness"] = robustness(T, fcfg)
    T["report"]["robustness_seconds"] = round(time.perf_counter() - t, 1)
    T["baseline_table"].round(4).to_csv(od / "baseline_comparison.csv", index=False)
    pd.DataFrame(T["report"]["ablation"]).round(4).to_csv(od / "feature_ablation.csv", index=False)
    tp = T["test_preds"]
    cols = ["zone_id", "issuance_date", "target_date", "horizon", "season", "resource", "y", "pred", "lower",
            "median", "upper", "naive_pred"]
    iv = tp[cols].rename(columns={"y": "actual", "pred": "point"})
    iv["issuance_date"] = iv.issuance_date.dt.strftime("%Y-%m-%d")
    iv["target_date"] = iv.target_date.dt.strftime("%Y-%m-%d")
    iv["horizon_hours"] = iv.horizon * 24
    iv["data_status"] = "simulation_based_test_period"
    iv.round(3).to_csv(od / "forecast_intervals.csv", index=False)
    (od / "evaluation_metrics.json").write_text(json.dumps(_clean(T["report"]), indent=2))
    return T


def generate_outputs(fcfg: dict | None = None) -> dict:
    from . import shortages as SH
    from .inference import ForecastEngine
    fcfg = fcfg or load_fcfg()
    od = out_dir(fcfg, "outputs")
    eng = ForecastEngine.load()
    t = time.perf_counter()
    fc, _ = eng._forecast_df(None, (24, 48, 72))
    lat_ms = 1000 * (time.perf_counter() - t)
    out = fc.copy()
    out["model_version"] = eng.version
    out["data_status"] = "simulation_based"
    out["warnings"] = out.warnings.map(lambda w: " | ".join(w))
    out.round(3).to_csv(od / "forecasts.csv", index=False)
    snap = SH.default_snapshot(eng.static.part1.centres, eng.static.part1.shelters)
    sh = SH.assess(fc, snap, eng.inputs.zones, fcfg, [1, 2, 3], eng.zone_names)
    sh["zone_name"] = sh.zone_id.map(eng.zone_names)
    sh["issuance_date"] = fc.issuance_date.iloc[0]
    sh["horizon_hours"] = sh.horizon_days * 24
    sh["model_version"] = eng.version
    sh.round(3).to_csv(od / "shortage_projections.csv", index=False)
    rows, geo_feats, summaries = [], [], {}
    for sc in fcfg["scenarios"]:
        res = eng.simulate_scenario(sc)
        summaries[sc["id"]] = res["summary"]
        f = res["_frames"]
        c = pd.DataFrame(res["comparison"])
        s3 = f["shortages"][f["shortages"].horizon_days == 3][["zone_id", "resource", "shortage_category", "unmet_demand",
                                                               "unmet_demand_conservative", "accessible_supply"]]
        c = c.merge(s3.assign(horizon_hours=72), on=["zone_id", "resource", "horizon_hours"], how="left")
        c.insert(0, "scenario_id", sc["id"])
        c.insert(1, "scenario_label", sc["label"])
        rows.append(c)
        g = eng.export_geojson(72, forecasts=f["forecast"], shortages=f["shortages"], scenario_id=sc["id"])
        if sc["id"] == "baseline":
            Path(od / "demand_forecast_map.geojson").write_text(json.dumps(g))
        geo_feats += g["features"]
    pd.concat(rows, ignore_index=True).round(3).to_csv(od / "scenario_results.csv", index=False)
    (od / "demand_forecast_map_scenarios.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": geo_feats}))
    (od / "scenario_summary.json").write_text(json.dumps(_clean(summaries), indent=2))
    # Latency benchmarks
    lat = {}
    for name, fn in {"forecast_all_zones": lambda: eng.forecast_all_zones(),
                     "forecast_zone": lambda: eng.forecast_zone("Z09", 48),
                     "estimate_shortages": lambda: eng.estimate_shortages(),
                     "explain_forecast": lambda: eng.explain_forecast("Z09", 48),
                     "simulate_scenario": lambda: eng.simulate_scenario({"temperature_delta_c": -4, "duration_days": 3})}.items():
        fn()
        ts = []
        for _ in range(3):
            t = time.perf_counter(); fn(); ts.append(1000 * (time.perf_counter() - t))
        lat[name] = round(float(np.median(ts)), 1)
    (od / "inference_latency_ms.json").write_text(json.dumps({"first_call_forecast_ms": round(lat_ms, 1), **lat}, indent=2))
    return {"forecasts": out, "shortages": sh, "scenarios": summaries, "latency_ms": lat}
