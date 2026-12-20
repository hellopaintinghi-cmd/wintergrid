"""Shortage assessment on top of demand forecasts (NOT allocation: that is Part 4).

Supply accessible to a zone is conditional on an inventory snapshot:
* explicit ``zone_assignments`` {zone: {resource: qty}} are used as given, or otherwise
* a PROVISIONAL allocation splits each site's available stock (stock - reserved) across the zones in
  its service radius, in proportion to their central forecast demand. Each unit is assigned to exactly
  one zone (no double counting). A site with no zone in range serves its nearest zone.

Window demand for horizon H days:
* consumables and durable items: SUM of daily forecasts over days 1..H
* shelter beds (occupancy): PEAK daily forecast over days 1..H (never summed)
Conservative demand uses the per-day P90 (summing P90s is deliberately conservative, not a joint quantile).
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from ml.preprocessing.common import distance_matrix_km

from .dataset import RESOURCES

SUPPLY_KEY = {"blankets": "blankets_stock", "food_packages": "food_packages_stock",
              "warm_clothing": "warm_clothing_stock", "shelter_beds": "capacity_beds"}


def default_snapshot(centres: pd.DataFrame, shelters: pd.DataFrame) -> dict:
    """Part 1 inventory as a snapshot (synthetic). Shelter supply = bed capacity."""
    sites = []
    for _, c in centres.iterrows():
        sites.append({"site_id": c.centre_id, "type": "donation_centre", "latitude": c.latitude, "longitude": c.longitude,
                      "stock": {r: float(c[SUPPLY_KEY[r]]) for r in RESOURCES if r != "shelter_beds"}, "reserved": {}})
    for _, s in shelters.iterrows():
        sites.append({"site_id": s.shelter_id, "type": "shelter", "latitude": s.latitude, "longitude": s.longitude,
                      "stock": {"shelter_beds": float(s.capacity_beds)}, "reserved": {}})
    return {"sites": sites, "incoming": [], "zone_assignments": None, "source": "part1_synthetic_snapshot"}


def validate_snapshot(snap: dict) -> dict:
    if not isinstance(snap, dict) or ("sites" not in snap and not snap.get("zone_assignments")):
        raise ValueError("inventory snapshot needs 'sites' (list) or 'zone_assignments' (dict)")
    for s in snap.get("sites", []):
        for k in ("site_id", "latitude", "longitude", "stock"):
            if k not in s:
                raise ValueError(f"site missing {k!r}: {s}")
        for r, q in list(s["stock"].items()) + list(s.get("reserved", {}).items()):
            if r not in RESOURCES:
                raise ValueError(f"unknown resource {r!r} at site {s['site_id']}")
            if q is None or q < 0:
                raise ValueError(f"negative or missing quantity for {r} at {s['site_id']}")
    for inc in snap.get("incoming", []):
        if inc.get("resource") not in RESOURCES or inc.get("quantity", -1) < 0:
            raise ValueError(f"invalid incoming entry {inc}")
    return snap


def window_demand(fc: pd.DataFrame, H: int, kinds: dict[str, str]) -> pd.DataFrame:
    """fc: rows (zone_id, resource, horizon, point, lower, upper). Returns per zone × resource window demand."""
    g = fc[fc.horizon <= H]
    rows = []
    for (z, r), x in g.groupby(["zone_id", "resource"]):
        agg = np.max if kinds[r] == "peak" else np.sum
        rows.append({"zone_id": z, "resource": r, "horizon_days": H, "demand_central": float(agg(x.point)),
                     "demand_lower": float(agg(x.lower)), "demand_upper": float(agg(x.upper)),
                     "aggregation": "peak" if kinds[r] == "peak" else "sum"})
    return pd.DataFrame(rows)


def provisional_allocation(snap: dict, zones: pd.DataFrame, demand: pd.DataFrame, radius_km: float) -> pd.DataFrame:
    """Per zone × resource accessible supply. Conserves every site's available quantity exactly."""
    zids = zones.zone_id.to_numpy()
    alloc = {(z, r): 0.0 for z in zids for r in RESOURCES}
    reserved_total = {r: 0.0 for r in RESOURCES}
    if snap.get("zone_assignments"):
        for z, d in snap["zone_assignments"].items():
            for r, q in d.items():
                alloc[(z, r)] += float(q)
    else:
        sites = snap["sites"]
        if sites:
            D = distance_matrix_km([s["latitude"] for s in sites], [s["longitude"] for s in sites],
                                   zones.centroid_lat, zones.centroid_lon)
            dem = demand.pivot(index="zone_id", columns="resource", values="demand_central").reindex(zids).fillna(0)
            for i, s in enumerate(sites):
                in_r = np.flatnonzero(D[i] <= radius_km)
                if len(in_r) == 0:
                    in_r = np.array([int(np.argmin(D[i]))])
                for r, q in s["stock"].items():
                    res = float(s.get("reserved", {}).get(r, 0.0))
                    reserved_total[r] += min(res, q)
                    avail = max(0.0, q - res)
                    w = dem[r].to_numpy()[in_r] if r in dem else np.zeros(len(in_r))
                    w = w / w.sum() if w.sum() > 0 else np.full(len(in_r), 1 / len(in_r))
                    for j, share in zip(in_r, w):
                        alloc[(zids[j], r)] += avail * share
    for inc in snap.get("incoming", []):
        if inc.get("zone_id"):
            alloc[(inc["zone_id"], inc["resource"])] += float(inc["quantity"])
    out = pd.DataFrame([{"zone_id": z, "resource": r, "accessible_supply": v} for (z, r), v in alloc.items()])
    out.attrs["reserved_total"] = reserved_total
    return out


def categorize(supply: float, central: float, upper: float, high_thr: float) -> str:
    if supply >= upper:
        return "adequately_supplied"
    if supply >= central:
        return "potential_shortage"
    if central <= 0 or supply / central >= high_thr:
        return "high_shortage"
    return "critical_shortage"


def assess(fc: pd.DataFrame, snap: dict, zones: pd.DataFrame, fcfg: dict, horizons: list[int],
           zone_names: dict[str, str] | None = None) -> pd.DataFrame:
    snap = validate_snapshot(snap)
    kinds = {r: v["aggregate"] for r, v in fcfg["resources"].items()}
    units = {r: v["unit"] for r, v in fcfg["resources"].items()}
    out = []
    for H in horizons:
        dem = window_demand(fc, H, kinds)
        sup = provisional_allocation(snap, zones, dem, fcfg["shortage"]["service_radius_km"])
        x = dem.merge(sup, on=["zone_id", "resource"], how="left")
        x["accessible_supply"] = x.accessible_supply.fillna(0.0)
        x["unmet_demand"] = np.maximum(0, x.demand_central - x.accessible_supply)
        x["unmet_demand_conservative"] = np.maximum(0, x.demand_upper - x.accessible_supply)
        x["coverage_pct"] = np.where(x.demand_central > 0, np.minimum(100, 100 * x.accessible_supply / x.demand_central), 100.0)
        x["shortage_category"] = [categorize(s, c, u, fcfg["shortage"]["high_threshold"])
                                  for s, c, u in zip(x.accessible_supply, x.demand_central, x.demand_upper)]
        x["unit"] = x.resource.map(units)
        x["supply_basis"] = "explicit_zone_assignments" if snap.get("zone_assignments") else \
            "provisional_proportional_allocation_within_radius"
        x["explanation"] = [_explain(r, zone_names) for _, r in x.iterrows()]
        out.append(x)
    return pd.concat(out, ignore_index=True)


def _explain(r: pd.Series, names: dict | None) -> str:
    zn = (names or {}).get(r.zone_id, r.zone_id)
    win = f"{int(r.horizon_days) * 24} h"
    what = "peak occupied beds" if r.aggregation == "peak" else f"total {r.unit}"
    if r.shortage_category == "adequately_supplied":
        return (f"{zn}: accessible supply ({r.accessible_supply:.0f}) covers even the upper estimate of {what} "
                f"over the next {win} ({r.demand_upper:.0f}).")
    gap = r.unmet_demand if r.unmet_demand > 0 else r.unmet_demand_conservative
    basis = "central forecast" if r.unmet_demand > 0 else "upper (P90) estimate"
    return (f"{zn} may need about {gap:.0f} additional {r.unit} within {win}: the {basis} of {what} "
            f"({r.demand_central:.0f} central, {r.demand_upper:.0f} upper) exceeds its provisionally accessible supply "
            f"({r.accessible_supply:.0f}; coverage {r.coverage_pct:.0f}%). Provisional estimate; allocation is decided in Part 4.")


def summarize(sh: pd.DataFrame) -> dict[str, Any]:
    s = sh.groupby(["horizon_days", "resource"]).agg(
        demand_central=("demand_central", "sum"), supply=("accessible_supply", "sum"),
        unmet=("unmet_demand", "sum"), unmet_conservative=("unmet_demand_conservative", "sum"),
        zones_critical=("shortage_category", lambda c: int((c == "critical_shortage").sum())),
        zones_any_shortage=("shortage_category", lambda c: int((c != "adequately_supplied").sum())))
    return {f"{h}d|{r}": {k: (float(v) if not isinstance(v, (int, np.integer)) else int(v)) for k, v in row.items()}
            for (h, r), row in s.iterrows()}
