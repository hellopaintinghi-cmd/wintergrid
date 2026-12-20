"""Plan object and the allocation → packing → routing pipeline shared by the optimiser, baselines and replanning."""
from __future__ import annotations

import copy
from collections import defaultdict
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np

from .allocation import baselines as BL
from .allocation.constraints import build_problem
from .allocation.solver import place_shelter_beds, solve_allocation
from .common import RESOURCES, clock, stable_hash
from .routing.distance_matrix import TravelMatrix
from .routing.vehicle_routing import VehicleDay, day_windows, leg, pack_shipments, route_day
from .routing.volunteer_assignment import Crew, fleet_capacity_minutes, form_crews, plan_dates
from .schemas import PlanningSnapshot

PRIORITY = {0: "critical", 1: "high", 2: "normal", None: "unranked"}


@dataclass
class Plan:
    """A PROPOSED plan. Nothing is reserved, dispatched or confirmed."""
    snapshot: PlanningSnapshot
    strategy: str
    assignments: list[dict]
    routes: list[dict]
    unrouted: list[dict]
    crews: list[Crew]
    beds: dict
    solver: dict
    version: int = 1
    parent_plan_id: str | None = None
    plan_id: str = ""
    metrics: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def seal(self) -> "Plan":
        body = [self.snapshot.snapshot_id, self.strategy, self.version, self.parent_plan_id,
                [(a["shipment_id"], a["volunteer_id"], a["items"], a["pickup_min"], a["delivery_min"]) for a in self.assignments]]
        self.plan_id = "PLAN-" + stable_hash(body, 12)
        for a in self.assignments:
            a["assignment_id"] = f"{self.plan_id}:{a['shipment_id']}"
        return self

    def delivered(self) -> dict[tuple[str, str], int]:
        out: dict = defaultdict(int)
        for a in self.assignments:
            for r, q in a["items"].items():
                out[a["destination_id"], r] += q
        return dict(out)

    def to_dict(self, include_snapshot: bool = False) -> dict[str, Any]:
        d = {"plan_id": self.plan_id, "parent_plan_id": self.parent_plan_id, "version": self.version,
             "snapshot_id": self.snapshot.snapshot_id, "scenario_id": self.snapshot.scenario_id, "strategy": self.strategy,
             "horizon_hours": self.snapshot.horizon_hours, "demand_mode": self.snapshot.demand_mode,
             "plan_start_date": self.snapshot.plan_start_date, "status": "proposed", "requires_human_approval": True,
             "data_status": "simulation_based", "solver": self.solver, "metrics": self.metrics, "assignments": self.assignments,
             "routes": self.routes, "unrouted": self.unrouted, "shelter_bed_placement": self.beds, "notes": self.notes,
             "warnings": self.snapshot.warnings, "provenance": self.snapshot.provenance}
        if include_snapshot:
            d["snapshot"] = self.snapshot.model_dump()
        return copy.deepcopy(d)


def site_hours(s: PlanningSnapshot) -> dict[str, list[tuple[int, int]]]:
    return {c.centre_id: day_windows(c.open_min, c.close_min) for c in s.centres} | \
           {d.destination_id: day_windows(d.open_min, d.close_min) for d in s.destinations}


def route_window(ships: list[dict], crews: list[Crew], s: PlanningSnapshot, m: TravelMatrix, cfg: dict, now: float = 0.0,
                 kept: dict[tuple[str, int], dict] | None = None, time_limit_s: float | None = None) -> tuple[list[dict], list[dict], list[dict]]:
    """Route shipments day by day around already `kept` routes. Returns (new_routes, unrouted, day_info)."""
    kept, hours, sc, vc = kept or {}, site_hours(s), cfg["solver"], cfg["volunteers"]
    used = defaultdict(float)
    for (v, _), r in kept.items():
        used[v] += r["end_min"] - r["start_min"]
    open_, new, info = list(ships), [], []
    cyc = {}
    for q in ships:
        cyc[q["shipment_id"]] = q["load_units"] * (2 * m.minutes(q["centre_id"], q["destination_id"]) + 2 * vc["handling_fixed_min"])
    overnight = {d.destination_id for d in s.destinations if d.close_min < d.open_min}
    for day, date in enumerate(plan_dates(s)):
        off, fleet, cap_day, cap_night = day * 1440, [], 0.0, 0.0
        if now >= off + 1440:
            continue
        for c in crews:
            left = c.hours * 60 - used[c.volunteer_id]
            if not c.works_on(date) or left < 20:
                continue
            k = kept.get((c.volunteer_id, day))
            early, late, mx, km, start = max(c.shift[0], int(np.ceil(now - off))), c.shift[1], min(vc["max_daily_hours"] * 60, left), c.max_km, c.base
            if k:
                last = k["stops"][-1]
                early, start = max(early, int(np.ceil(last["end_min"] - off))), last["location"]
                duty = k["start_min"] - off
                allowed = min(vc["max_daily_hours"] * 60, left + k["end_min"] - k["start_min"])
                late = int(min(late, duty + allowed))
                mx, km = late - early, c.max_km - (k["km"] - k["return_km"])
            if late - early < 20 or km <= 0:
                continue
            fleet.append(VehicleDay(c.volunteer_id, start, c.base, c.vehicle, c.capacity, early, late, mx, km))
            cap_day += c.capacity * min(mx, late - early) * sc["transport_efficiency"]
            cap_night += c.capacity * max(0, late - max(early, 1080)) * sc["transport_efficiency"]
        pick, a, b = [], 0.0, 0.0
        for q in sorted(open_, key=lambda q: (-q["value"], q["shipment_id"])):
            z = cyc[q["shipment_id"]]
            if len(pick) >= sc["max_shipments_per_day"]:
                break
            if q["destination_id"] in overnight:
                if b + z > cap_night * 1.2:
                    continue
                b += z
            if a + z > cap_day * 1.2:
                continue
            a += z
            pick.append(q)
        routes, inf = route_day(pick, fleet, m, hours, cfg, time_limit_s)
        info.append({"day": day + 1, "date": str(date.date()), **inf, "offered": len(pick)})
        done = set()
        for r in routes:
            done |= {x["shipment_id"] for x in r["stops"]}
            used[r["volunteer_id"]] += r["end_min"] - r["start_min"]
            r = {**r, "day": day + 1, "date": str(date.date()), "start_min": r["start_min"] + off, "end_min": r["end_min"] + off,
                 "stops": [{**x, "start_min": round(x["start_min"] + off, 2), "end_min": round(x["end_min"] + off, 2)} for x in r["stops"]]}
            new.append(r)
        info[-1]["routed"] = len(done)
        open_ = [q for q in open_ if q["shipment_id"] not in done]
    return new, open_, info


def merge_routes(kept: dict[tuple[str, int], dict], new: list[dict]) -> dict[tuple[str, int], dict]:
    """Append new stops behind the kept part of each volunteer-day."""
    out = dict(kept)
    for r in new:
        key = (r["volunteer_id"], r["day"] - 1)
        k = out.get(key)
        out[key] = r if k is None else {**k, "stops": k["stops"] + r["stops"], "end_min": r["end_min"], "return_km": r["return_km"],
                                        "km": round(k["km"] - k["return_km"] + r["km"], 3)}
    return out


def to_assignments(routes: list[dict], ships: dict[str, dict], m: TravelMatrix) -> list[dict]:
    out = []
    for r in routes:
        t = defaultdict(dict)
        for x in r["stops"]:
            t[x["shipment_id"]][x["type"]] = x
        for sid, e in t.items():
            q = ships[sid]
            out.append({"assignment_id": "", "shipment_id": sid, "volunteer_id": r["volunteer_id"], "vehicle": r["vehicle"], "day": r["day"],
                        "centre_id": q["centre_id"], "destination_id": q["destination_id"], "zone_id": q["zone_id"], "items": q["items"],
                        "load_units": q["load_units"], "pickup_min": e["pickup"]["start_min"], "delivery_min": e["delivery"]["end_min"],
                        "pickup_time": clock(e["pickup"]["start_min"]), "delivery_time": clock(e["delivery"]["end_min"]),
                        "direct_road_km": round(m.km(q["centre_id"], q["destination_id"]), 2), "route_km": round(r["km"], 2),
                        "priority": PRIORITY[q["tier"]], "status": q.get("status", "proposed")})
    return sorted(out, key=lambda a: (a["delivery_min"], a["shipment_id"]))


def beds_for(s: PlanningSnapshot, m: TravelMatrix, cfg: dict) -> dict:
    zs = [(z.zone_id, z.beds_needed) for z in s.zones if z.beds_needed > 0]
    if not zs or not s.shelter_beds:
        return {"status": "not_applicable", "placements": [], "needed": sum(n for _, n in zs), "placed": 0, "unplaced": sum(n for _, n in zs)}
    cdp = {d.zone_id: d.destination_id for d in s.destinations if d.kind == "community_point"}
    anchor = {d.zone_id: cdp.get(d.zone_id, d.destination_id) for d in s.destinations}
    zs = [x for x in zs if x[0] in anchor]
    km = np.array([[m.km(anchor[z], b.shelter_id) for b in s.shelter_beds] for z, _ in zs])
    r = place_shelter_beds(zs, [(b.shelter_id, b.capacity) for b in s.shelter_beds], km, cfg["destinations"]["shelter_beds_max_travel_km"])
    r["note"] = "Suggested placement for the PEAK night (occupancy, not a sum over nights). Total need includes current residents."
    return r


def make_plan(s: PlanningSnapshot, m: TravelMatrix, method: str, cfg: dict, time_limit_s: float | None = None) -> Plan:
    """method: an optimisation strategy or a baseline name. Both pass through the same packing and routing."""
    crews = form_crews(s, m, cfg)
    cap = fleet_capacity_minutes(crews, s, cfg)
    p = build_problem(s, m, cfg, cap)
    repaired = False

    def execute(x, values, rank):
        ships = pack_shipments(x, p, cfg, values, rank)
        for i, q in enumerate(ships):
            q["shipment_id"] = f"S{i + 1:04d}"
        routes, unrouted, info = route_window(ships, crews, s, m, cfg, time_limit_s=time_limit_s)
        if unrouted:                                              # second pass: use time left behind each planned route
            kept = merge_routes({}, routes)
            extra, unrouted, more = route_window(unrouted, crews, s, m, cfg, kept=kept, time_limit_s=time_limit_s)
            routes = sorted(merge_routes(kept, extra).values(), key=lambda r: (r["day"], r["volunteer_id"]))
            info += [{**i, "pass": 2} for i in more]
        return ships, routes, unrouted, info

    if method in BL.BASELINES:
        x = BL.BASELINES[method](p)
        alloc = {"status": "rule_based", "stages": [], "seconds": 0.0}
        ships, routes, unrouted, info = execute(x, None, BL.service_rank(p, method))
    else:
        alloc = solve_allocation(p, method, cfg, time_limit_s)
        ships, routes, unrouted, info = execute(alloc["x"], alloc["weights"], None)
        tot, lost = sum(q["load_units"] for q in ships), sum(q["load_units"] for q in unrouted)
        if tot and lost / tot > cfg["solver"]["repair_threshold"]:
            # Repair: tell the allocation stage how much the fleet really carried, then re-optimise once.
            cyc = p.cycle_minutes(cfg)
            ci, di = {c: i for i, c in enumerate(p.centres)}, {d: i for i, d in enumerate(p.dests)}
            gone = {q["shipment_id"] for q in unrouted}
            p2 = replace(p, fleet_capacity_minutes=sum(q["load_units"] * cyc[ci[q["centre_id"]], di[q["destination_id"]]]
                                                       for q in ships if q["shipment_id"] not in gone))
            alloc2 = solve_allocation(p2, method, cfg, time_limit_s)
            alt = execute(alloc2["x"], alloc2["weights"], None)
            val = lambda sh, un: sum(q["value"] for q in sh) - sum(q["value"] for q in un)  # noqa: E731
            if val(alt[0], alt[2]) > val(ships, unrouted):
                (ships, routes, unrouted, info), alloc, repaired = alt, alloc2, True
    by_id = {q["shipment_id"]: q for q in ships}
    solver = {"allocation_status": alloc["status"], "allocation_seconds": alloc["seconds"], "stages": alloc["stages"],
              "routing": info, "routing_seconds": round(sum(i["seconds"] for i in info), 2), "repaired": repaired,
              "optimality_note": "Allocation 'optimal' is proven within the configured gap for the allocation model only. Routes come "
                                 "from a heuristic search: feasible and checked, not proven optimal. The decomposed plan is not globally optimal."}
    return Plan(s, method, to_assignments(routes, by_id, m), routes, unrouted, crews, beds_for(s, m, cfg), solver, notes=list(p.notes)).seal()


# ---------------------------------------------------------------------------------------------- verification
def verify_plan(plan: Plan, m: TravelMatrix, cfg: dict, now: float = 0.0) -> list[str]:
    """Independent check of every hard constraint. An empty list means the plan is executable as proposed.

    Stops before `now` are history: their recorded distance is used, because the road network may have changed since.
    Routes marked `needs_confirmation` may only carry goods that were already on board; their limits are not enforced,
    and they are listed for a coordinator instead of being treated as executable.
    """
    s, err, hours = plan.snapshot, [], site_hours(plan.snapshot)
    ids = [a["shipment_id"] for a in plan.assignments]
    if len(ids) != len(set(ids)):
        err.append("a shipment is assigned twice")
    sent, got = defaultdict(int), plan.delivered()
    for a in plan.assignments:
        for r, q in a["items"].items():
            if q < 0 or q != int(q):
                err.append(f"{a['shipment_id']}: invalid quantity {q}")
            sent[a["centre_id"], r] += q
    for c in s.centres:
        for r in RESOURCES:
            if sent[c.centre_id, r] > c.available(r):
                err.append(f"{c.centre_id}: {r} over-allocated ({sent[c.centre_id, r]} > {c.available(r)})")
    for d in s.destinations:
        for r in RESOURCES:
            fixed = sum(a["items"].get(r, 0) for a in plan.assignments if a["destination_id"] == d.destination_id and a["status"] != "proposed")
            if got.get((d.destination_id, r), 0) > max(d.need.get(r, 0), fixed):
                err.append(f"{d.destination_id}: {r} exceeds outstanding need")
        if sum(got.get((d.destination_id, r), 0) * cfg["load_units"][r] for r in RESOURCES) > d.storage_units + 1e-6:
            err.append(f"{d.destination_id}: storage exceeded")
    crews, ships, seen, worked = {c.volunteer_id: c for c in plan.crews}, {a["shipment_id"]: a for a in plan.assignments}, set(), defaultdict(float)
    status, dates, routed = {v.volunteer_id: v.status for v in s.volunteers}, plan_dates(s), []
    for r in plan.routes:
        v, c, off = r["volunteer_id"], crews[r["volunteer_id"]], (r["day"] - 1) * 1440
        if (v, r["day"]) in seen:
            err.append(f"{v}: overlapping routes on day {r['day']}")
        seen.add((v, r["day"]))
        if r.get("needs_confirmation"):
            if any(ships[x["shipment_id"]]["status"] == "proposed" for x in r["stops"]):
                err.append(f"{v}: open shipment on a route that needs confirmation")
            routed += [(x["shipment_id"], x["type"]) for x in r["stops"]]
            continue
        future = any(x["start_min"] >= now for x in r["stops"])
        if status.get(v) != "available" and future and any(ships[x["shipment_id"]]["status"] == "proposed" for x in r["stops"]):
            err.append(f"{v}: not available")
        if not c.works_on(dates[r["day"] - 1]):
            err.append(f"{v}: does not work on {r['date']}")
        t, loc, load, km, board = r["start_min"], r["start"], 0.0, 0.0, set()
        if t - off < c.shift[0] - 0.1 or r["end_min"] - off > c.shift[1] + 0.1:
            err.append(f"{v}: outside shift")
        for x in r["stops"]:
            q = ships[x["shipment_id"]]
            routed.append((x["shipment_id"], x["type"]))
            dk, dt = leg(m, loc, x["location"], c.vehicle, cfg)
            if x["start_min"] >= now and x["start_min"] + 0.1 < t + dt:
                err.append(f"{v}: arrives at {x['location']} before it is possible")
            if not any(a - 0.1 <= x["start_min"] - off and x["end_min"] - off <= b + 0.1 for a, b in hours[x["location"]]):
                err.append(f"{v}: {x['location']} closed at {clock(x['start_min'])}")
            if x["location"] != q["centre_id" if x["type"] == "pickup" else "destination_id"]:
                err.append(f"{v}: wrong location for {x['shipment_id']}")
            if x["type"] == "pickup":
                board.add(x["shipment_id"]); load += q["load_units"]
            else:
                if x["shipment_id"] not in board:
                    err.append(f"{x['shipment_id']}: delivered before pickup")
                board.discard(x["shipment_id"]); load -= q["load_units"]
            if load > c.capacity + 0.01:
                err.append(f"{v}: vehicle overloaded ({load:.1f} > {c.capacity})")
            t, loc, km = x["end_min"], x["location"], km + (x["leg_km"] if x["start_min"] < now else dk)
        if board:
            err.append(f"{v}: undelivered load at end of route")
        km += leg(m, loc, r["end"], c.vehicle, cfg)[0]
        if km > c.max_km + 0.1:
            err.append(f"{v}: {km:.1f} km exceeds daily limit")
        if r["end_min"] - r["start_min"] > cfg["volunteers"]["max_daily_hours"] * 60 + 0.1:
            err.append(f"{v}: daily hours exceeded")
        worked[v] += r["end_min"] - r["start_min"]
    for v, t in worked.items():
        if t > crews[v].hours * 60 + 0.5:
            err.append(f"{v}: window hours exceeded")
    if sorted(routed) != sorted((i, k) for i in ids for k in ("delivery", "pickup")):
        err.append("routes and assignments do not match")
    return err
