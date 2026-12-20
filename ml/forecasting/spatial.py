"""GeoJSON for the MapLibre digital twin: Part 1 geometries + forecasts, shortages and WVI (EPSG:4326)."""
from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
import pandas as pd

from .dataset import RESOURCES


def forecast_geodataframe(zones: gpd.GeoDataFrame, fc: pd.DataFrame, shortages: pd.DataFrame | None,
                          meta: dict) -> gpd.GeoDataFrame:
    rows = []
    for z, g in fc.groupby("zone_id"):
        r = {"zone_id": z}
        for _, x in g.iterrows():
            key = f"{x.resource}_{int(x.horizon_hours)}h"
            r[key] = round(float(x.point), 1)
            r[f"{key}_lower"] = round(float(x.lower), 1)
            r[f"{key}_upper"] = round(float(x.upper), 1)
            r[f"{key}_change_vs_last_obs"] = None if pd.isna(x.last_observed) else round(float(x.point - x.last_observed), 1)
        r["wvi_score"] = round(float(g.wvi_score.iloc[0]), 2)
        r["any_ood_input"] = int(g.ood_flag.any())
        r["history_fallback_used"] = int((~g.history_available).any())
        rows.append(r)
    df = pd.DataFrame(rows)
    if shortages is not None and len(shortages):
        H = int(shortages.horizon_days.max())
        s = shortages[shortages.horizon_days == H]
        for res in RESOURCES:
            x = s[s.resource == res].set_index("zone_id")
            df[f"{res}_{H * 24}h_unmet"] = df.zone_id.map(x.unmet_demand).round(1)
            df[f"{res}_{H * 24}h_unmet_conservative"] = df.zone_id.map(x.unmet_demand_conservative).round(1)
            df[f"{res}_{H * 24}h_shortage"] = df.zone_id.map(x.shortage_category)
    for k, v in meta.items():
        df[k] = v if not isinstance(v, (dict, list)) else json.dumps(v)
    df["official_boundary"] = 0
    base = zones[["zone_id", "zone_name", "geometry"]].to_crs("EPSG:4326")
    return gpd.GeoDataFrame(base.merge(df, on="zone_id"), geometry="geometry", crs="EPSG:4326")


def write_geojson(g: gpd.GeoDataFrame, path: Path) -> None:
    path = Path(path)
    if path.exists():
        path.unlink()
    g.to_file(path, driver="GeoJSON")
