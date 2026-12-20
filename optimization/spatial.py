"""MapLibre-ready GeoJSON layers (EPSG:4326): zone coverage, road-following routes, facilities."""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from shapely.geometry import mapping

from .allocation.fairness import zone_coverage, zone_index
from .common import RESOURCES, clock
from .planning import Plan
from .routing.distance_matrix import TravelMatrix
from .routing.road_graph import RoadGraph
from .routing.shortest_path import shortest_path


def _meta(plan: Plan) -> dict:
    return {"plan_id": plan.plan_id, "strategy": plan.strategy, "scenario_id": plan.snapshot.scenario_id}


def _fc(feats: list, plan: Plan) -> dict:
    return {"type": "FeatureCollection", "features": feats,
            "metadata": _meta(plan) | {"crs": "EPSG:4326", "data_status": "simulation_based", "provenance": plan.snapshot.provenance}}


def coverage_layer(plan: Plan, zones_gdf, before: dict[tuple[str, str], float], cfg: dict) -> dict:
    """before: {(zone, resource): coverage share} from the Part 3 provisional split."""
    cov = zone_coverage(plan.snapshot, plan.delivered(), cfg).set_index(["zone_id", "resource"])
    idx, z = zone_index(cov.reset_index(), cfg), {x.zone_id: x for x in plan.snapshot.zones}
    placed = defaultdict(int)
    for q in plan.beds["placements"]:
        placed[q["zone_id"]] += q["people"]
    feats = []
    for _, g in zones_gdf.to_crs("EPSG:4326").iterrows():
        if g.zone_id not in z:
            continue
        p = {"zone_id": g.zone_id, "zone_name": g.zone_name, "wvi": z[g.zone_id].wvi, "coverage_after": round(float(idx[g.zone_id]), 4),
             "beds_needed": z[g.zone_id].beds_needed, "beds_placed": placed[g.zone_id], "official_boundary": False, **_meta(plan)}
        for r in RESOURCES:
            c = cov.loc[(g.zone_id, r)]
            p |= {f"{r}_need": int(c.need), f"{r}_allocated": int(c.delivered), f"{r}_unmet": int(c.unmet),
                  f"{r}_coverage_after": round(float(c.coverage), 4), f"{r}_coverage_before": round(float(before.get((g.zone_id, r), 0)), 4)}
        feats.append({"type": "Feature", "id": g.zone_id, "geometry": mapping(g.geometry), "properties": p})
    return _fc(feats, plan)


def routes_layer(plan: Plan, g: RoadGraph, m: TravelMatrix) -> dict:
    """One LineString per volunteer-day, following real roads. Facilities off the network carry a snap distance."""
    feats, node = [], {k: int(m.node[i]) for k, i in m.pos.items()}
    cache: dict = {}
    for r in plan.routes:
        seq, coords = [r["start"]] + [x["location"] for x in r["stops"]] + [r["end"]], []
        for a, b in zip(seq, seq[1:]):
            if node[a] == node[b]:
                continue
            if (a, b) not in cache:
                cache[a, b] = shortest_path(g, node[a], node[b])["coordinates"]
            coords += cache[a, b][1 if coords else 0:]
        if len(coords) < 2:
            continue
        ids = list(dict.fromkeys(x["shipment_id"] for x in r["stops"]))
        feats.append({"type": "Feature", "id": f"{r['volunteer_id']}-D{r['day']}", "geometry": {"type": "LineString", "coordinates": coords},
                      "properties": {"volunteer_id": r["volunteer_id"], "vehicle": r["vehicle"], "day": r["day"], "date": r["date"],
                                     "start": clock(r["start_min"]), "end": clock(r["end_min"]), "road_km": round(r["km"], 2),
                                     "stops": [x["location"] for x in r["stops"]], "shipments": ids, "status": "proposed",
                                     "max_snap_m": round(float(max(m.snap_m[m.pos[k]] for k in seq)), 1), **_meta(plan)}})
    return _fc(feats, plan)


def facilities_layer(plan: Plan, m: TravelMatrix) -> dict:
    s, got, sent = plan.snapshot, plan.delivered(), defaultdict(int)
    for a in plan.assignments:
        for r, q in a["items"].items():
            sent[a["centre_id"], r] += q
    used = {a["volunteer_id"] for a in plan.assignments}

    def pt(i, o, **p):
        return {"type": "Feature", "id": i, "geometry": {"type": "Point", "coordinates": [o.longitude, o.latitude]},
                "properties": {"id": i, "road_snap_m": round(float(m.snap_m[m.pos[i]]), 1), **p}}

    f = [pt(c.centre_id, c, kind="donation_centre", **{f"{r}_stock": c.stock.get(r, 0) for r in RESOURCES},
            **{f"{r}_sent": sent[c.centre_id, r] for r in RESOURCES}, **{f"{r}_emergency_reserve": c.emergency_reserve.get(r, 0) for r in RESOURCES}) for c in s.centres]
    f += [pt(d.destination_id, d, kind=d.kind, zone_id=d.zone_id, hypothetical_site=d.kind == "community_point", **{f"{r}_need": d.need.get(r, 0) for r in RESOURCES},
             **{f"{r}_allocated": got.get((d.destination_id, r), 0) for r in RESOURCES}) for d in s.destinations]
    f += [pt(v.volunteer_id, v, kind="volunteer_start", status=v.status, vehicle=v.vehicle_type, used_in_plan=v.volunteer_id in used) for v in s.volunteers]
    return _fc(f, plan)


def write(path: Path, fc: dict) -> None:
    Path(path).write_text(json.dumps(fc))
