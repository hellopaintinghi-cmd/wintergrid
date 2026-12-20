"""Capacitated multi-depot pickup-and-delivery routing with time windows (OR-Tools), one problem per plan day.

Decomposition: the allocation stage fixes lane quantities (centre → destination); lanes are packed into
shipments that fit the vehicles; each day routes the most valuable open shipments; what cannot be
served is carried to the next day and, after the last day, reported as unrouted.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np
from ortools.constraint_solver import pywrapcp, routing_enums_pb2

from ..common import RESOURCES
from .distance_matrix import TravelMatrix


@dataclass
class VehicleDay:
    """One volunteer's remaining working window on one day."""
    volunteer_id: str
    start: str
    end: str
    vehicle: str
    capacity: float
    earliest: int             # minutes of day
    latest: int
    max_minutes: float
    max_km: float


# ------------------------------------------------------------------------------------------------ packing
def pack_shipments(x: np.ndarray, p, cfg: dict, values: np.ndarray | None = None, rank: np.ndarray | None = None) -> list[dict]:
    """Split every lane into vehicle-sized mixed loads. Tier 0 = first 60% of a destination's need, then 1, 2."""
    sc, out = cfg["shipments"], []
    brk = cfg["segments"]["breaks"]
    n_rank = max(1, int(rank.max()) if rank is not None else 1)
    for d in range(x.shape[1]):
        need = float((p.need[d] + p.base[d]) @ p.load)
        done = float(p.base[d] @ p.load)
        lanes = sorted((c for c in range(x.shape[0]) if x[c, d].sum() > 0), key=lambda c: (p.km[c, d], c))
        for c in lanes:
            q = x[c, d].astype(int)
            total = float(q @ p.load)
            sizes, left, big = [], total, total * sc["large_share"]
            while left > 1e-9:
                z = sc["large_units"] if big >= sc["large_units"] * 0.5 and left > sc["medium_units"] else (
                    sc["medium_units"] if left > sc["small_units"] else sc["small_units"])
                z = min(left, z - 2)                          # 2 units of slack for integer rounding
                sizes.append(z)
                left -= z
                big -= z
            cum, prev, acc = np.cumsum(sizes) / total, np.zeros(len(RESOURCES), dtype=int), 0
            for share in cum:
                upto = np.floor(q * min(1.0, share) + 1e-6).astype(int) if share < 1 - 1e-9 else q
                items = upto - prev
                prev = upto
                if items.sum() == 0:
                    continue
                load = float(items @ p.load)
                cov = done / need if need > 0 else 1.0
                tier = 0 if cov < brk[0] else 1 if cov < brk[1] else 2
                if rank is not None:
                    value, tier = load * (1 + 3 * (1 - rank[d] / n_rank)), None
                else:
                    value = load * (4, 2, 1)[tier] * (float(values[d].mean()) if values is not None else 1.0)
                done += load
                out.append({"centre_id": p.centres[c], "destination_id": p.dests[d], "zone_id": p.zone_of[d],
                            "items": {r: int(i) for r, i in zip(RESOURCES, items)}, "load_units": round(load, 2),
                            "tier": tier, "value": value, "seq": acc})
                acc += 1
    return out


# ------------------------------------------------------------------------------------------------ timing
def leg(m: TravelMatrix, a: str, b: str, vehicle: str, cfg: dict) -> tuple[float, float]:
    """(km, minutes) for a vehicle type; bicycles are slower than the assumed road speeds."""
    km, t = m.km(a, b), m.minutes(a, b)
    if vehicle == "bicycle":
        t = max(t, 60 * km / cfg["volunteers"]["bicycle_speed_kmh"])
    return km, t


def handling(load: float, cfg: dict) -> float:
    return cfg["volunteers"]["handling_fixed_min"] + cfg["volunteers"]["handling_min_per_unit"] * load


def day_windows(open_min: int, close_min: int) -> list[tuple[int, int]]:
    return [(open_min, min(close_min, 1440))] if close_min > open_min else [(0, close_min), (open_min, 1440)]


def simulate(vd: VehicleDay, stops: list[tuple[str, dict]], m: TravelMatrix, hours: dict, cfg: dict,
             depart: float | None = None) -> dict | None:
    """Feasible schedule for [('pickup'|'delivery', shipment), ...], or None if any constraint fails.

    Without `depart`, finds the earliest finish and then the LATEST departure that keeps it, so volunteers do not
    wait on duty for a shelter that opens in the evening.
    """
    if depart is None:
        first = _pass(vd, stops, m, hours, cfg, vd.earliest)
        if first is None:
            return None
        lo, hi = float(vd.earliest), first["end_min"]
        while hi - lo > 0.5:
            mid = (lo + hi) / 2
            r = _pass(vd, stops, m, hours, cfg, mid)
            lo, hi = (mid, hi) if r and r["end_min"] <= first["end_min"] + 1e-3 else (lo, mid)
        depart = lo
    r = _pass(vd, stops, m, hours, cfg, depart)
    return r if r and r["end_min"] - r["start_min"] <= vd.max_minutes + 0.02 else None


def _pass(vd, stops, m, hours, cfg, depart) -> dict | None:
    loc, t, km, load, rows, onboard = vd.start, float(depart), 0.0, 0.0, [], set()
    for kind, sh in stops:
        to = sh["centre_id"] if kind == "pickup" else sh["destination_id"]
        dk, dt = leg(m, loc, to, vd.vehicle, cfg)
        if not np.isfinite(dt):
            return None
        svc = handling(sh["load_units"], cfg)
        arrive = t + dt
        begin = next((max(arrive, a) for a, b in hours[to] if max(arrive, a) + svc <= b + 1e-6), None)
        if begin is None:
            return None
        if kind == "pickup":
            onboard.add(sh["shipment_id"])
            load += sh["load_units"]
        else:
            if sh["shipment_id"] not in onboard:
                return None
            onboard.discard(sh["shipment_id"])
            load -= sh["load_units"]
        if load > vd.capacity + 1e-6:
            return None
        km, t, loc = km + dk, begin + svc, to
        rows.append({"type": kind, "location": to, "shipment_id": sh["shipment_id"], "start_min": round(begin, 2),
                     "end_min": round(t, 2), "load_after": round(load, 2), "leg_km": round(dk, 3)})
    if onboard or not rows:
        return None
    dk, dt = leg(m, loc, vd.end, vd.vehicle, cfg)
    finish = t + dt
    if not np.isfinite(dt) or finish > vd.latest + 1e-6 or km + dk > vd.max_km + 1e-6:
        return None
    return {"stops": rows, "start_min": round(depart, 2), "end_min": round(finish, 2), "km": round(km + dk, 3), "return_km": round(dk, 3)}


# ------------------------------------------------------------------------------------------------ solvers
def route_day(ships: list[dict], fleet: list[VehicleDay], m: TravelMatrix, hours: dict, cfg: dict,
              time_limit_s: float | None = None) -> tuple[list[dict], dict]:
    """Returns (routes, info). Falls back to the deterministic greedy router if OR-Tools finds nothing."""
    t0, sc = time.perf_counter(), cfg["solver"]
    limit = sc["routing_time_limit_s"] if time_limit_s is None else time_limit_s
    if not ships or not fleet:
        return [], {"status": "empty", "seconds": 0.0}
    routes, status = None, "time_limit_without_solution"
    if limit >= 1:
        routes, status = _ortools(ships, fleet, m, hours, cfg, limit)
    if routes is None:
        routes, status = greedy_routes(ships, fleet, m, hours, cfg), "fallback_greedy"
    return routes, {"status": status, "seconds": round(time.perf_counter() - t0, 2), "shipments": len(ships), "vehicles": len(fleet)}


def _ortools(ships, fleet, m, hours, cfg, limit):
    V, S = len(fleet), len(ships)
    loc = [f.start for f in fleet] + [f.end for f in fleet] + [s["centre_id"] for s in ships] + [s["destination_id"] for s in ships]
    ix = np.array([m.pos[a] for a in loc])
    svc = np.zeros(len(loc))
    svc[2 * V:] = np.tile([handling(s["load_units"], cfg) for s in ships], 2)
    big = 10 ** 7
    km = np.where(np.isfinite(m.dist_km), m.dist_km, 1e4)[np.ix_(ix, ix)]
    base = np.where(np.isfinite(m.time_min), m.time_min, 1e5)[np.ix_(ix, ix)]
    mgr = pywrapcp.RoutingIndexManager(len(loc), V, list(range(V)), list(range(V, 2 * V)))
    rt = pywrapcp.RoutingModel(mgr)
    dist = rt.RegisterTransitMatrix(np.rint(km * 1000).astype(int).tolist())
    rt.SetArcCostEvaluatorOfAllVehicles(dist)
    trans = {}
    for bike in {f.vehicle == "bicycle" for f in fleet}:
        t = np.maximum(base, 60 * km / cfg["volunteers"]["bicycle_speed_kmh"]) if bike else base
        trans[bike] = rt.RegisterTransitMatrix(np.ceil((t + svc[:, None]) * 60).astype(int).tolist())
    rt.AddDimensionWithVehicleTransits([trans[f.vehicle == "bicycle"] for f in fleet], 12 * 3600, 86400, False, "time")
    T = rt.GetDimensionOrDie("time")
    demand = [0] * (2 * V) + [int(np.ceil(s["load_units"] * 10)) for s in ships] + [-int(np.ceil(s["load_units"] * 10)) for s in ships]
    cb = rt.RegisterUnaryTransitVector(demand)
    rt.AddDimensionWithVehicleCapacity(cb, 0, [int(f.capacity * 10) for f in fleet], True, "load")
    rt.AddDimensionWithVehicleCapacity(dist, 0, [int(f.max_km * 1000) for f in fleet], True, "km")
    solver = rt.solver()
    for v, f in enumerate(fleet):
        T.CumulVar(rt.Start(v)).SetRange(int(f.earliest * 60), int(f.latest * 60))
        T.CumulVar(rt.End(v)).SetRange(int(f.earliest * 60), int(f.latest * 60))
        T.SetSpanUpperBoundForVehicle(int(f.max_minutes * 60), v)
        soft = cfg["volunteers"]["soft_daily_hours"] * 3600             # workload balance: discourage long days
        T.SetSoftSpanUpperBoundForVehicle(pywrapcp.BoundCost(int(soft), 2), v)
        rt.AddVariableMinimizedByFinalizer(T.CumulVar(rt.End(v)))
        rt.AddVariableMaximizedByFinalizer(T.CumulVar(rt.Start(v)))
    T.SetSpanCostCoefficientForAllVehicles(1)                       # 1 second ~ 1 metre: avoids idle waiting
    top = max(s["value"] for s in ships)
    for k, s in enumerate(ships):
        a, b = mgr.NodeToIndex(2 * V + k), mgr.NodeToIndex(2 * V + S + k)
        rt.AddPickupAndDelivery(a, b)
        solver.Add(rt.VehicleVar(a) == rt.VehicleVar(b))
        solver.Add(T.CumulVar(a) <= T.CumulVar(b))
        pen = int(200_000 + big * s["value"] / top)
        rt.AddDisjunction([a], pen)
        rt.AddDisjunction([b], pen)
        for i, place in ((a, s["centre_id"]), (b, s["destination_id"])):
            h = handling(s["load_units"], cfg)
            win = [(int(x * 60), int((y - h) * 60)) for x, y in hours[place] if y - h >= x]
            if not win:
                return None, "invalid_window"
            T.CumulVar(i).SetRange(win[0][0], win[-1][1])
            for (_, e1), (b2, _) in zip(win, win[1:]):
                T.CumulVar(i).RemoveInterval(e1 + 1, b2 - 1)
    prm = pywrapcp.DefaultRoutingSearchParameters()
    prm.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PARALLEL_CHEAPEST_INSERTION
    prm.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    prm.solution_limit = int(cfg["solver"]["routing_solution_limit"])
    prm.time_limit.FromMilliseconds(int(limit * 1000))
    t = time.perf_counter()
    sol = rt.SolveWithParameters(prm)
    el = time.perf_counter() - t
    if sol is None:
        return None, "no_solution"
    routes = []
    for v, f in enumerate(fleet):
        i, stops = sol.Value(rt.NextVar(rt.Start(v))), []
        while not rt.IsEnd(i):
            k = mgr.IndexToNode(i) - 2 * V
            stops.append(("pickup", ships[k]) if k < S else ("delivery", ships[k - S]))
            i = sol.Value(rt.NextVar(i))
        if stops:
            r = simulate(f, stops, m, hours, cfg, sol.Value(T.CumulVar(rt.Start(v))) / 60) or simulate(f, stops, m, hours, cfg)
            if r is None:
                r, stops = _trim(f, stops, m, hours, cfg)
            if r:
                routes.append({"volunteer_id": f.volunteer_id, "vehicle": f.vehicle, "start": f.start, "end": f.end, **r})
    return routes, "feasible_heuristic" if el < limit * 0.98 else "feasible_time_limited"


def _trim(f, stops, m, hours, cfg):
    """Integer rounding can break a tight schedule: remove the last shipment until the route is feasible."""
    while stops:
        last = stops[-1][1]["shipment_id"]
        stops = [x for x in stops if x[1]["shipment_id"] != last]
        r = simulate(f, stops, m, hours, cfg) if stops else None
        if r:
            return r, stops
    return None, []


def greedy_routes(ships, fleet, m, hours, cfg) -> list[dict]:
    """Deterministic fallback: largest vehicles first, each repeatedly adds the most valuable feasible round trip."""
    open_, routes = sorted(ships, key=lambda s: (-s["value"], s["shipment_id"])), []
    for f in sorted(fleet, key=lambda f: (-f.capacity, f.volunteer_id)):
        stops, best = [], None
        while True:
            trip = None
            for s in open_:
                if s["load_units"] > f.capacity:
                    continue
                cand = stops + [("pickup", s), ("delivery", s)]
                r = simulate(f, cand, m, hours, cfg)
                if r:
                    trip, best, load = [s], r, s["load_units"]
                    for e in open_:                                  # fill up with loads for the same lane or centre
                        if e is not s and e["centre_id"] == s["centre_id"] and load + e["load_units"] <= f.capacity:
                            t2 = trip + [e]
                            c2 = stops + [("pickup", q) for q in t2] + [("delivery", q) for q in t2]
                            r2 = simulate(f, c2, m, hours, cfg)
                            if r2:
                                trip, best, load = t2, r2, load + e["load_units"]
                    stops = stops + [("pickup", q) for q in trip] + [("delivery", q) for q in trip]
                    break
            if trip is None:
                break
            ids = {q["shipment_id"] for q in trip}
            open_ = [s for s in open_ if s["shipment_id"] not in ids]
        if stops:
            routes.append({"volunteer_id": f.volunteer_id, "vehicle": f.vehicle, "start": f.start, "end": f.end, **best})
    return routes
