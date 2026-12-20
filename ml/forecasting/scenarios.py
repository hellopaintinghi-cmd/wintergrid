"""Demand-surge / what-if scenarios (all HYPOTHETICAL). No retraining.

Demand side (need):
  * temperature_delta_c / wind_delta_kmh are applied to the observed days t0-(duration-1)..t0 (the cold wave is
    already under way) AND to the target days t0+1..t0+3. All weather features (rolling means, anomalies,
    cold-day runs, forecast weather) are recomputed from the modified daily series. Apparent temperature
    moves by Δt + coeff·Δwind (Steadman wind sensitivity, from the Part 2 config).
  * vulnerable_population_factor scales homeless and elderly counts, so the WVI dimensions and static features
    are recomputed. Because zone demographics never varied in the training history, the models cannot learn
    a response to them. An explicit ASSUMPTION-BASED scaling (demand ∝ factor^elasticity) is therefore applied
    and reported.
Supply side (availability; never reduces need):
  * inventory_factor, shelter_capacity_factor, additional_inventory {resource: qty} change only the inventory
    snapshot used by the shortage layer. Donations are split across donation centres in proportion to stock.
"""
from __future__ import annotations

import copy
from typing import Any

import numpy as np
import pandas as pd

from . import shortages as SH
from .dataset import RESOURCES

FIELDS = {"temperature_delta_c": (0.0, -15.0, 10.0), "wind_delta_kmh": (0.0, -20.0, 40.0),
          "duration_days": (1.0, 1.0, 14.0), "vulnerable_population_factor": (1.0, 0.5, 3.0),
          "inventory_factor": (1.0, 0.0, 5.0), "shelter_capacity_factor": (1.0, 0.0, 5.0)}
ELASTICITY = 1.0


def validate(sc: dict) -> dict:
    if not isinstance(sc, dict):
        raise TypeError("scenario must be a dict")
    allowed = set(FIELDS) | {"id", "label", "additional_inventory", "description"}
    unknown = set(sc) - allowed
    if unknown:
        raise ValueError(f"unknown scenario fields {sorted(unknown)}; allowed {sorted(allowed)}")
    out = {"id": str(sc.get("id", "custom")), "label": sc.get("label", "HYPOTHETICAL custom scenario")}
    for k, (d, lo, hi) in FIELDS.items():
        try:
            v = float(sc.get(k, d))
        except (TypeError, ValueError):
            raise ValueError(f"{k} must be numeric") from None
        if not lo <= v <= hi:
            raise ValueError(f"{k}={v} outside [{lo}, {hi}]")
        out[k] = v
    add = sc.get("additional_inventory") or {}
    if not isinstance(add, dict) or any(r not in RESOURCES or float(q) < 0 for r, q in add.items()):
        raise ValueError(f"additional_inventory must map resources {RESOURCES} to non-negative quantities")
    out["additional_inventory"] = {r: float(q) for r, q in add.items()}
    return out


def modified_weather(weather: pd.DataFrame, issuance: pd.Timestamp, sc: dict, coeff: float) -> pd.DataFrame:
    w = weather.copy()
    start = issuance - pd.Timedelta(days=int(sc["duration_days"]) - 1)
    m = (w.date >= start) & (w.date <= issuance + pd.Timedelta(days=3))
    dt, dw = sc["temperature_delta_c"], sc["wind_delta_kmh"]
    for c in ("temp_min_c", "temp_max_c", "temp_mean_c", "apparent_temp_min_c", "apparent_temp_max_c"):
        w.loc[m, c] = w.loc[m, c] + dt
    w.loc[m, "wind_speed_max_kmh"] = np.maximum(0, w.loc[m, "wind_speed_max_kmh"] + dw)
    w.loc[m, "wind_speed_mean_kmh"] = np.maximum(0, w.loc[m, "wind_speed_mean_kmh"] + dw / 2)
    w.loc[m, "apparent_temp_mean_c"] = w.loc[m, "apparent_temp_mean_c"] + dt + coeff * dw
    return w


def modified_snapshot(snap: dict, sc: dict) -> dict:
    s = copy.deepcopy(snap)
    centres = [x for x in s["sites"] if x.get("type") != "shelter"]
    for site in s["sites"]:
        for r in list(site["stock"]):
            f = sc["shelter_capacity_factor"] if r == "shelter_beds" else sc["inventory_factor"]
            site["stock"][r] = site["stock"][r] * f
    for r, q in sc["additional_inventory"].items():
        holders = [x for x in (centres if r != "shelter_beds" else s["sites"]) if r in x["stock"]] or centres
        tot = sum(x["stock"].get(r, 0) for x in holders)
        for x in holders:
            share = x["stock"].get(r, 0) / tot if tot > 0 else 1 / len(holders)
            x["stock"][r] = x["stock"].get(r, 0) + q * share
    s["source"] = f"{snap.get('source', 'snapshot')} modified by scenario {sc['id']}"
    return s


def run_scenario(engine, scenario: dict, issuance_date: str | None = None,
                 inventory_snapshot: dict | None = None) -> dict[str, Any]:
    sc = validate(copy.deepcopy(scenario))
    iss = engine._issuance(issuance_date)
    base_snap = inventory_snapshot or SH.default_snapshot(engine.static.part1.centres, engine.static.part1.shelters)
    coeff = engine.static.vcfg["context"]["apparent_temp_wind_coeff_c_per_kmh"]
    base_fc, _ = engine._forecast_df(iss.strftime("%Y-%m-%d"), (24, 48, 72))
    w = modified_weather(engine.inputs.weather, iss, sc, coeff)
    f = sc["vulnerable_population_factor"]
    factors = {"homeless_population_factor": f, "elderly_population_factor": f} if f != 1 else None
    new_fc, _ = engine._forecast_df(iss.strftime("%Y-%m-%d"), (24, 48, 72), weather=w, static_factors=factors,
                                    demand_scale=f ** ELASTICITY)
    snap = modified_snapshot(base_snap, sc)
    base_sh = SH.assess(base_fc, copy.deepcopy(base_snap), engine.inputs.zones, engine.fcfg, [1, 2, 3], engine.zone_names)
    new_sh = SH.assess(new_fc, snap, engine.inputs.zones, engine.fcfg, [1, 2, 3], engine.zone_names)
    k = ["zone_id", "resource", "horizon_hours"]
    cmp = base_fc[k + ["point", "upper"]].merge(new_fc[k + ["point", "upper", "zone_name", "unit"]], on=k,
                                                suffixes=("_baseline", "_scenario"))
    cmp["change"] = cmp.point_scenario - cmp.point_baseline
    cmp["change_pct"] = np.where(cmp.point_baseline > 0, 100 * cmp.change / cmp.point_baseline, np.nan)
    city = cmp.groupby(["resource", "horizon_hours"])[["point_baseline", "point_scenario"]].sum()
    city["change_pct"] = 100 * (city.point_scenario / city.point_baseline.replace(0, np.nan) - 1)
    shk = ["zone_id", "resource", "horizon_days"]
    shc = base_sh[shk + ["shortage_category", "unmet_demand"]].merge(
        new_sh[shk + ["shortage_category", "unmet_demand", "explanation"]], on=shk, suffixes=("_baseline", "_scenario"))
    worse = shc[(shc.horizon_days == 3) & (shc.shortage_category_baseline != shc.shortage_category_scenario)]
    top = cmp[cmp.horizon_hours == 72].sort_values("change", ascending=False).head(5)
    c72 = city.xs(72, level="horizon_hours")
    lead_r = c72.change_pct.idxmax()
    unmet_b = base_sh[base_sh.horizon_days == 3].unmet_demand.sum()
    unmet_s = new_sh[new_sh.horizon_days == 3].unmet_demand.sum()
    expl = (f"{sc['label']}: city-wide 72 h-ahead demand changes by " +
            ", ".join(f"{r.replace('_', ' ')} {c72.loc[r, 'change_pct']:+.0f}%" for r in RESOURCES) +
            f". Largest relative increase: {lead_r.replace('_', ' ')}. Largest zone increase: "
            f"{top.iloc[0].zone_id} {top.iloc[0].resource.replace('_', ' ')} (+{top.iloc[0].change:.0f} {top.iloc[0].unit}). "
            f"Zone-resource pairs changing shortage category over 72 h: {len(worse)}; total central unmet demand over "
            f"72 h (all resources, mixed units) {unmet_b:.0f} → {unmet_s:.0f}. Supply changes affect shortages only, not need.")
    return {"meta": engine.meta(scenario=sc, hypothetical=True, issuance_date=iss.strftime("%Y-%m-%d")),
            "summary": {"scenario_id": sc["id"], "label": sc["label"], "explanation": expl,
                        "city_demand": {f"{r}|{h}h": {"baseline": round(float(v.point_baseline), 1),
                                                     "scenario": round(float(v.point_scenario), 1),
                                                     "change_pct": round(float(v.change_pct), 2)}
                                        for (r, h), v in city.iterrows()},
                        "largest_zone_increases_72h": engine._records(top[["zone_id", "zone_name", "resource", "unit",
                                                                            "point_baseline", "point_scenario", "change"]]),
                        "shortage_category_changes_72h": int(len(worse)),
                        "unmet_central_72h_baseline": round(float(unmet_b), 1),
                        "unmet_central_72h_scenario": round(float(unmet_s), 1),
                        "population_adjustment": f ** ELASTICITY},
            "comparison": engine._records(cmp),
            "shortages_scenario": engine._records(new_sh[new_sh.horizon_days == 3]),
            "_frames": {"forecast": new_fc, "shortages": new_sh, "baseline_forecast": base_fc, "baseline_shortages": base_sh}}
