"""Builds a validated, versioned planning snapshot from Parts 1-3.

Demand semantics (verified against Part 3): forecasts are DAILY quantities for target days 1..3.
* blankets, food, clothing: window demand = SUM of the daily forecasts for days 1..H (new requests per day).
* shelter beds: occupancy, window demand = PEAK night. Never summed, never transported.
Each zone's window demand is split ONCE: its shelters' verified requests first, the rest to the zone's
community distribution point (CDP). If requests exceed the forecast, the request is honoured and a warning is added.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from ml.forecasting.shortages import window_demand
from ml.preprocessing.common import PROJECT_ROOT

from .common import RESOURCES, window
from .schemas import Centre, Destination, PlanningSnapshot, ShelterBeds, Volunteer, Zone

P = PROJECT_ROOT / "data/processed"
MODE_COL = {"expected": "demand_central", "conservative": "demand_upper", "custom": "demand_central"}


class SnapshotBuilder:
    def __init__(self, ocfg: dict, forecast_engine, graph):
        self.c, self.fe, self.g = ocfg, forecast_engine, graph
        z = forecast_engine.inputs.zones.drop(columns="geometry").set_index("zone_id")
        node, dist = graph.snap(z.centroid_lat, z.centroid_lon)
        self.zones = z
        self.cdp = pd.DataFrame({"latitude": graph.lat[node], "longitude": graph.lon[node], "offset_m": dist}, index=z.index)
        self.centres = pd.read_csv(P / "resource_inventory.csv")
        self.shelters = pd.read_csv(P / "shelters.csv")
        self.volunteers = pd.read_csv(P / "volunteers.csv")
        u = pd.read_csv(P / "vulnerability/uncertainty_analysis.csv")
        u = u.drop_duplicates("zone_id").set_index("zone_id")
        lo = next((c for c in u if "lower" in c), None)
        hi = next((c for c in u if "upper" in c), None)
        self.wvi_range = {k: (float(r[lo]), float(r[hi])) for k, r in u.iterrows()} if lo and hi else {}
        self.static = forecast_engine.static.static_frame().set_index("zone_id")

    def build(self, horizon: int = 72, demand_mode: str = "expected", demand_source: str = "max",
              issuance_date: str | None = None, forecasts: pd.DataFrame | None = None, inventory: dict | None = None,
              demand_factor: float | dict = 1.0, inventory_factor: float = 1.0, scenario_id: str = "baseline") -> PlanningSnapshot:
        """`inventory`: optional {centre_id: {stock, reserved, incoming}} overriding the Part 1 synthetic stock."""
        if demand_mode not in MODE_COL:
            raise ValueError(f"demand_mode must be one of {sorted(MODE_COL)}")
        if horizon not in (24, 48, 72):
            raise ValueError("horizon must be 24, 48 or 72 hours")
        if demand_source not in ("forecast", "requests", "max"):
            raise ValueError("demand_source must be forecast, requests or max")
        unknown = set(inventory or {}) - set(self.centres.centre_id)
        if unknown:
            raise ValueError(f"unknown centres in inventory: {sorted(unknown)}")
        c, H, warnings = self.c, horizon // 24, []
        fc = forecasts if forecasts is not None else self.fe._forecast_df(issuance_date, (24, 48, 72))[0]
        kinds = {r: v["aggregate"] for r, v in self.fe.fcfg["resources"].items()}
        w = window_demand(fc, H, kinds).set_index(["zone_id", "resource"])
        col = MODE_COL[demand_mode]
        fac = (lambda r: float(demand_factor.get(r, 1.0))) if isinstance(demand_factor, dict) else (lambda r: float(demand_factor))
        zones, dests = [], []
        for zid, z in self.zones.iterrows():
            dem = {r: {k: round(float(w.loc[(zid, r), f"demand_{k}"]) * fac(r), 3) for k in ("lower", "central", "upper")}
                   for r in RESOURCES + ["shelter_beds"]}
            key = col.replace("demand_", "")
            st = self.static.loc[zid]
            wvi = float(fc[fc.zone_id == zid].wvi_score.iloc[0])
            lo, hi = self.wvi_range.get(zid, (None, None))
            zones.append(Zone(zone_id=zid, zone_name=z.zone_name, wvi=round(wvi, 2), wvi_lower=lo, wvi_upper=hi,
                              priority_population=float(st.priority_population), demand=dem,
                              beds_needed=int(round(dem["shelter_beds"][key]))))
            target = {r: int(round(dem[r][key])) for r in RESOURCES}
            req_total = dict.fromkeys(RESOURCES, 0)
            for _, s in self.shelters[self.shelters.zone_id == zid].iterrows():
                req = {"blankets": int(s.blankets_required), "food_packages": int(s.food_packages_required_daily) * H,
                       "warm_clothing": int(s.warm_clothing_required)}
                need = dict.fromkeys(RESOURCES, 0) if demand_source == "forecast" else dict(req)
                for r in RESOURCES:
                    req_total[r] += need[r]
                o, cl = window(f"{s.opening_time}-{s.closing_time}")
                dests.append(Destination(destination_id=s.shelter_id, kind="shelter", zone_id=zid, latitude=s.latitude,
                                         longitude=s.longitude, need=need, verified_request=req,
                                         storage_units=float(s.capacity_beds * c["destinations"]["shelter_storage_units_per_bed"]),
                                         open_min=o, close_min=cl))
            rest = {}
            for r in RESOURCES:
                if demand_source == "requests":
                    rest[r] = 0
                    continue
                if req_total[r] > target[r]:
                    warnings.append(f"{zid}: verified shelter requests for {r} ({req_total[r]}) exceed the {demand_mode} "
                                    f"forecast ({target[r]}); the requests are used")
                rest[r] = max(0, target[r] - req_total[r])
            o, cl = window(c["destinations"]["cdp_hours"])
            dests.append(Destination(destination_id=f"CDP-{zid}", kind="community_point", zone_id=zid,
                                     latitude=float(self.cdp.latitude[zid]), longitude=float(self.cdp.longitude[zid]), need=rest,
                                     storage_units=c["destinations"]["cdp_storage_units"], open_min=o, close_min=cl))
        centres = []
        for _, x in self.centres.iterrows():
            o, cl = window(x.operating_hours)
            ov = (inventory or {}).get(x.centre_id, {})
            stock = ov.get("stock") or {r: int(x[f"{r}_stock"] * inventory_factor) for r in RESOURCES}
            reserved, incoming = ov.get("reserved", {}), ov.get("incoming", {})
            er = {r: int(max(0, stock.get(r, 0) + incoming.get(r, 0) - reserved.get(r, 0)) * c["emergency_reserve_fraction"])
                  for r in RESOURCES}
            centres.append(Centre(centre_id=x.centre_id, zone_id=x.zone_id, latitude=x.latitude, longitude=x.longitude,
                                  stock=stock, reserved=reserved, incoming=incoming, emergency_reserve=er, open_min=o,
                                  close_min=cl, vehicle_count=int(x.vehicle_count),
                                  vehicle_capacity_units=float(x.vehicle_capacity_units)))
        vols = [Volunteer(volunteer_id=v.volunteer_id, latitude=v.latitude, longitude=v.longitude, status=v.assignment_status,
                          availability=v.availability, hours_in_window=float(v.available_hours_per_week),
                          vehicle_type=v.vehicle_type if isinstance(v.vehicle_type, str) else "none",
                          capacity_units=float(v.vehicle_capacity_units)) for _, v in self.volunteers.iterrows()]
        beds = [ShelterBeds(shelter_id=s.shelter_id, zone_id=s.zone_id, capacity=int(s.capacity_beds),
                            occupied=int(s.current_occupancy)) for _, s in self.shelters.iterrows()]
        if demand_mode == "conservative":
            warnings.append("conservative mode sums per-day P90 forecasts: deliberately pessimistic, not a joint P90 or a guaranteed bound")
        n_as = sum(v.status == "assigned" for v in vols)
        if n_as:
            warnings.append(f"{n_as} volunteers are already assigned (delivery details unknown) and are left untouched")
        iss = pd.Timestamp(fc.issuance_date.iloc[0])
        snap = PlanningSnapshot(issuance_timestamp=str(fc.issuance_timestamp.iloc[0]),
                                plan_start_date=str((iss + pd.Timedelta(days=1)).date()), horizon_hours=horizon,
                                demand_mode=demand_mode, demand_source=demand_source, scenario_id=scenario_id,
                                forecast_version=self.fe.version, wvi_version=self.fe.static.vengine.version if hasattr(self.fe.static.vengine, "version") else None,
                                centres=centres, destinations=dests, volunteers=vols, zones=zones, shelter_beds=beds,
                                warnings=warnings, provenance=PROVENANCE).seal()
        return snap


PROVENANCE: dict[str, Any] = {
    "roads": "real (OpenStreetMap)", "weather": "real (ERA5 reanalysis) with simulated forecast error",
    "demand": "forecasts of SYNTHETIC demand", "inventory": "synthetic", "shelters": "synthetic", "volunteers": "synthetic",
    "community_points": "HYPOTHETICAL: road node nearest each demo-zone centroid", "zones": "demo grid, not official wards",
    "travel_times": "assumed road-type speeds, no live traffic"}


def matrix_points(s: PlanningSnapshot) -> list[dict]:
    """Every location that may appear in a plan, in a stable order."""
    out = [{"id": c.centre_id, "latitude": c.latitude, "longitude": c.longitude} for c in s.centres]
    out += [{"id": d.destination_id, "latitude": d.latitude, "longitude": d.longitude} for d in s.destinations]
    return out + [{"id": v.volunteer_id, "latitude": v.latitude, "longitude": v.longitude} for v in s.volunteers]
