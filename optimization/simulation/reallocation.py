"""Event-driven replanning with minimal change. Simulation only: no locking, reservations or concurrency control.

Order of operations
  1. classify assignments at the event time: completed / in_transit / proposed
  2. apply the event to a COPY of the snapshot
  3. keep completed and in-transit deliveries, and every proposed one the event does not touch
  4. released shipments that are still valid keep their id and are offered to other volunteers
  5. the allocation model fills what is still missing from the remaining stock, around the kept routes
In-transit volunteers are never redirected; conflicts are listed for human confirmation.
"""
from __future__ import annotations

import re
from collections import defaultdict

import numpy as np

from ..allocation.constraints import build_problem
from ..allocation.solver import solve_allocation
from ..common import RESOURCES
from ..planning import Plan, beds_for, merge_routes, route_window, site_hours, to_assignments
from ..routing.distance_matrix import TravelMatrix
from ..routing.vehicle_routing import leg, pack_shipments
from ..routing.volunteer_assignment import fleet_capacity_minutes
from ..schemas import PlanningSnapshot, ReallocationEvent
from .events import apply_event

TIER = {"critical": 0, "high": 1, "normal": 2, "unranked": 1}


def parse_clock(t: str) -> float:
    k = re.fullmatch(r"D([1-3]) ([01]\d|2[0-3]):([0-5]\d)", t)
    if not k:
        raise ValueError(f"event time must look like 'D1 14:30', got {t!r}")
    return (int(k[1]) - 1) * 1440 + int(k[2]) * 60 + int(k[3])


def classify(plan: Plan, now: float) -> dict[str, str]:
    return {a["shipment_id"]: "completed" if a["delivery_min"] <= now else "in_transit" if a["pickup_min"] < now else "proposed"
            for a in plan.assignments}


def _rebuild(r: dict, drop: set[str], m: TravelMatrix, cfg: dict, now: float) -> dict | None:
    """Route without `drop`. Legs already driven keep their recorded distance; future legs use the current road
    network and are pushed later when a detour takes longer. Unreachable future legs give km = inf."""
    stops = [dict(x) for x in r["stops"] if x["shipment_id"] not in drop]
    if not stops:
        return None
    change, prev = {}, 0.0
    for x in r["stops"]:
        change[x["shipment_id"], x["type"]] = x["load_after"] - prev
        prev = x["load_after"]
    loc, km, load, t = r["start"], 0.0, 0.0, None
    before = {(x["shipment_id"], x["type"]): (r["stops"][i - 1]["location"] if i else r["start"]) for i, x in enumerate(r["stops"])}
    for x in stops:
        load += change[x["shipment_id"], x["type"]]
        x["load_after"] = round(load, 2)
        if x["start_min"] >= now or loc != before[x["shipment_id"], x["type"]]:
            dk, dt = leg(m, loc, x["location"], r["vehicle"], cfg)
            x["leg_km"] = round(dk, 3)
            if t is not None and t + dt > x["start_min"] + 0.05:
                late = t + dt - x["start_min"]
                x["start_min"], x["end_min"] = round(x["start_min"] + late, 2), round(x["end_min"] + late, 2)
        km, loc, t = km + x["leg_km"], x["location"], x["end_min"]
    dk, dt = leg(m, loc, r["end"], r["vehicle"], cfg)
    first = leg(m, r["start"], stops[0]["location"], r["vehicle"], cfg)[1]
    begin = r["start_min"] if stops[0]["start_min"] < now else max(r["start_min"], stops[0]["start_min"] - first)
    return {**r, "stops": stops, "start_min": round(begin, 2), "end_min": round(t + dt, 2), "km": round(km + dk, 3), "return_km": round(dk, 3)}


def _within_limits(r: dict, crew, hours: dict, cfg: dict, now: float) -> bool:
    off = (r["day"] - 1) * 1440
    return (np.isfinite(r["km"]) and r["km"] <= crew.max_km + 1e-6 and r["end_min"] - off <= crew.shift[1] + 1e-6
            and r["end_min"] - r["start_min"] <= cfg["volunteers"]["max_daily_hours"] * 60 + 0.02
            and all(x["start_min"] < now or any(a - 0.05 <= x["start_min"] - off and x["end_min"] - off <= b + 0.05 for a, b in hours[x["location"]])
                    for x in r["stops"]))


def reoptimize(plan: Plan, event: ReallocationEvent, m_old: TravelMatrix, matrix_for, cfg: dict, ways_of=None, *, snapshot: PlanningSnapshot | None = None,
               actual: dict[str, str] | None = None, void: set[str] = frozenset(), cancelled: set[str] = frozenset(),
               release_late: bool = False, tag: str = "") -> tuple[Plan, dict]:
    """`matrix_for(snapshot)` returns the travel matrix; `ways_of(a, b)` the OSM ways on a leg (for road closures).

    Operational use (Part 5) may replace the simulated clock state with recorded facts: `snapshot` = current stock and
    need, `actual` = {shipment: completed | in_transit | proposed}, `void` = shipments already cancelled, `cancelled` =
    volunteers no longer available, `release_late` = reschedule unstarted loads whose planned pickup has passed,
    `tag` = makes new shipment ids unique when several revisions start from the same plan.
    """
    now = parse_clock(event.at)
    if now >= plan.snapshot.horizon_hours * 60:
        raise ValueError("event time is after the planning window")
    status = classify(plan, now) if actual is None else {a["shipment_id"]: actual.get(a["shipment_id"], "proposed") for a in plan.assignments}
    s, notes, cancelled_vols = apply_event(snapshot or plan.snapshot, event, plan, status)
    cancelled_vols = sorted({*cancelled_vols, *cancelled})
    m = matrix_for(s) if s.closed_ways != plan.snapshot.closed_ways else m_old
    by_id = {a["shipment_id"]: a for a in plan.assignments}
    fixed = {k for k, v in status.items() if v != "proposed"}
    release_valid, release_void = set(), {k for k in void if status.get(k) == "proposed"}
    if release_late:
        release_valid |= {a["shipment_id"] for a in plan.assignments if status[a["shipment_id"]] == "proposed" and a["pickup_min"] < now} - release_void
    confirm = []
    # -- who and what is affected
    for v in cancelled_vols:
        for a in plan.assignments:
            if a["volunteer_id"] == v and a["shipment_id"] not in release_void:
                if status[a["shipment_id"]] == "in_transit":
                    confirm.append({"shipment_id": a["shipment_id"], "volunteer_id": v, "reason": "volunteer cancelled while carrying this load; a coordinator must confirm hand-over"})
                elif status[a["shipment_id"]] == "proposed":
                    release_valid.add(a["shipment_id"])
    if event.type == "road_closed":
        closed = set(event.osm_way_ids)
        for r in plan.routes:
            loc, hit = r["start"], False
            for x in r["stops"]:
                if x["start_min"] >= now and not hit and x["location"] != loc:
                    hit = bool(closed & set(ways_of(loc, x["location"])))
                if hit:
                    if status[x["shipment_id"]] == "proposed":
                        release_valid.add(x["shipment_id"])
                    elif status[x["shipment_id"]] == "in_transit":
                        confirm.append({"shipment_id": x["shipment_id"], "volunteer_id": r["volunteer_id"], "reason": "planned road is closed; the driver needs a confirmed detour"})
                loc = x["location"]
            if not hit and r["end_min"] > now and loc != r["end"] and closed & set(ways_of(loc, r["end"])):
                notes.append(f"{r['volunteer_id']}: return trip on day {r['day']} needs a detour")
                release_valid |= {x["shipment_id"] for x in r["stops"] if status[x["shipment_id"]] == "proposed"}
    # -- stock and need limits after the event: void the least important shipments first
    def least_important(pool):
        return sorted(pool, key=lambda a: (-TIER[a["priority"]], -a["delivery_min"], a["shipment_id"]))

    for c in s.centres:
        for r in RESOURCES:
            pool = [a for a in plan.assignments if a["centre_id"] == c.centre_id and a["shipment_id"] not in release_void]
            over = sum(a["items"].get(r, 0) for a in pool) - c.available(r)
            for a in least_important(pool):
                if over <= 0:
                    break
                if a["shipment_id"] not in fixed and a["items"].get(r, 0) > 0:
                    release_void.add(a["shipment_id"])
                    over -= a["items"][r]
            if over > 0:
                notes.append(f"{c.centre_id}: {over} {r} already dispatched beyond the stock now available")
                for k in ("emergency_reserve",):                     # dispatched goods were real; release reserve to balance the books
                    getattr(c, k)[r] = max(0, c.emergency_reserve.get(r, 0) - over)
                c.stock[r] = max(c.stock.get(r, 0), sum(a["items"].get(r, 0) for a in pool if a["shipment_id"] in fixed) + c.reserved.get(r, 0)
                                 + c.emergency_reserve.get(r, 0) - c.incoming.get(r, 0))
    for d in s.destinations:
        for r in RESOURCES:
            pool = [a for a in plan.assignments if a["destination_id"] == d.destination_id and a["shipment_id"] not in release_void]
            over = sum(a["items"].get(r, 0) for a in pool) - d.need.get(r, 0)
            for a in least_important(pool):
                if over <= 0:
                    break
                if a["items"].get(r, 0) > 0:
                    if a["shipment_id"] not in fixed:
                        release_void.add(a["shipment_id"])
                        over -= a["items"][r]
                    elif status[a["shipment_id"]] == "in_transit":
                        confirm.append({"shipment_id": a["shipment_id"], "volunteer_id": a["volunteer_id"], "reason": f"{d.destination_id} no longer needs all of this load; redirect only if a coordinator confirms"})
                        over -= a["items"][r]
    release_valid -= release_void
    # -- keep the rest of every route; only routes that lose a stop or meet a closure are rebuilt
    kept, hours, crew_of = {}, site_hours(s), {c.volunteer_id: c for c in plan.crews}
    for r in plan.routes:
        ids = {x["shipment_id"] for x in r["stops"]}
        if not ids & (release_valid | release_void) and (event.type != "road_closed" or r["end_min"] <= now):
            kept[r["volunteer_id"], r["day"] - 1] = r
            continue
        while True:
            k = _rebuild(r, release_valid | release_void, m, cfg, now)
            if k is None or _within_limits(k, crew_of[r["volunteer_id"]], hours, cfg, now):
                break
            open_ = [x["shipment_id"] for x in k["stops"] if status[x["shipment_id"]] == "proposed"]
            if open_:                                             # offer the last open load to someone else
                release_valid.add(open_[-1])
                continue
            # Only goods already on board are left: keep the planned route and let a coordinator decide.
            confirm += [{"shipment_id": i, "volunteer_id": r["volunteer_id"], "reason": "the detour breaks this volunteer's limits or no road is left; a coordinator must decide"}
                        for i in sorted(ids) if status[i] == "in_transit"]
            left = [x for x in r["stops"] if x["shipment_id"] not in release_valid | release_void]
            k = {**(k if np.isfinite(k["km"]) else {**r, "stops": left}), "needs_confirmation": True}
            break
        if k:
            kept[r["volunteer_id"], r["day"] - 1] = k
    drop = release_valid | release_void
    crews = [c for c in plan.crews if c.volunteer_id not in cancelled_vols]
    keep_ids = set(by_id) - drop
    # -- residual problem
    p = build_problem(s, m, cfg)
    ci, di, ri = {c: i for i, c in enumerate(p.centres)}, {d: i for i, d in enumerate(p.dests)}, {r: i for i, r in enumerate(RESOURCES)}
    base = np.zeros_like(p.need)
    for k in keep_ids | release_valid:
        a = by_id[k]
        for r, q in a["items"].items():
            base[di[a["destination_id"]], ri[r]] += q
            p.supply[ci[a["centre_id"]], ri[r]] -= q
    p.supply, p.need, p.already = np.maximum(0, p.supply), np.maximum(0, p.need - base), base
    used = sum((r["end_min"] - max(r["start_min"], now)) * next((c.capacity for c in crews if c.volunteer_id == r["volunteer_id"]), 0)
               for r in kept.values() if r["end_min"] > now)
    left = max(0.0, 1 - now / (s.horizon_hours * 60))
    p.fleet_capacity_minutes = max(0.0, fleet_capacity_minutes(crews, s, cfg) * left - used * cfg["solver"]["transport_efficiency"])
    strategy = plan.strategy if plan.strategy in cfg["strategies"] else "balanced"
    alloc = solve_allocation(p, strategy, cfg)
    fresh = pack_shipments(alloc["x"], p, cfg, alloc["weights"])
    for i, q in enumerate(fresh):
        q["shipment_id"] = f"R{plan.version}{tag}-{i + 1:04d}"
    again = [{k: by_id[i][k] for k in ("shipment_id", "centre_id", "destination_id", "zone_id", "items", "load_units")} |
             {"tier": TIER[by_id[i]["priority"]], "value": by_id[i]["load_units"] * (40, 20, 10)[TIER[by_id[i]["priority"]]]} for i in sorted(release_valid)]
    new_routes, unrouted, info = route_window(again + fresh, crews, s, m, cfg, now=now, kept=kept)
    merged = merge_routes(kept, new_routes)
    ships = {q["shipment_id"]: {**q, "status": "proposed"} for q in again + fresh}
    for k in keep_ids:
        a = by_id[k]
        ships[k] = {x: a[x] for x in ("shipment_id", "centre_id", "destination_id", "zone_id", "items", "load_units")} | \
                   {"tier": TIER[a["priority"]], "status": status[k]}
    routes = sorted(merged.values(), key=lambda r: (r["day"], r["volunteer_id"]))
    solver = {"allocation_status": alloc["status"], "allocation_seconds": alloc["seconds"], "stages": alloc["stages"], "routing": info,
              "routing_seconds": round(sum(i["seconds"] for i in info), 2), "repaired": False,
              "optimality_note": "Residual plan around kept assignments; feasible and checked, not globally optimal."}
    new = Plan(s, plan.strategy, to_assignments(routes, ships, m), routes, unrouted, crews + [c for c in plan.crews if c.volunteer_id in cancelled_vols],
               beds_for(s, m, cfg), solver, version=plan.version + 1, parent_plan_id=plan.plan_id, notes=notes).seal()
    return new, summarise(plan, new, status, confirm, event, notes)


def summarise(old: Plan, new: Plan, status: dict, confirm: list, event: ReallocationEvent, notes: list[str]) -> dict:
    a, b = ({x["shipment_id"]: x for x in p.assignments} for p in (old, new))
    moved = [k for k in a.keys() & b.keys() if (a[k]["volunteer_id"], a[k]["pickup_min"]) != (b[k]["volunteer_id"], b[k]["pickup_min"])]
    gone, added = sorted(a.keys() - b.keys()), sorted(b.keys() - a.keys())
    seen = set()
    return {"event": event.model_dump(exclude_defaults=True), "old_plan_id": old.plan_id, "new_plan_id": new.plan_id,
            "state_at_event": {k: sum(v == k for v in status.values()) for k in ("completed", "in_transit", "proposed")},
            "unchanged": len(a.keys() & b.keys()) - len(moved), "modified": len(moved), "cancelled": len(gone), "new": len(added),
            "modified_ids": sorted(moved), "cancelled_ids": gone, "new_ids": added,
            "requires_confirmation": [c for c in confirm if not (c["shipment_id"] in seen or seen.add(c["shipment_id"]))], "notes": notes}
