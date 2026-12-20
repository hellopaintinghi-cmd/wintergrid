"""Explanations built only from the snapshot, the solved plan and the travel matrix."""
from __future__ import annotations

from collections import defaultdict

import numpy as np

from .allocation.fairness import zone_coverage
from .common import RESOURCES
from .planning import Plan
from .routing.distance_matrix import TravelMatrix

NAME = {"blankets": "blankets", "food_packages": "food packages", "warm_clothing": "warm clothing items"}


def explain_assignment(plan: Plan, a: dict, m: TravelMatrix, cfg: dict) -> dict:
    s = plan.snapshot
    d = next(x for x in s.destinations if x.destination_id == a["destination_id"])
    z = next(x for x in s.zones if x.zone_id == a["zone_id"])
    crew = next(c for c in plan.crews if c.volunteer_id == a["volunteer_id"])
    route = next(r for r in plan.routes if r["volunteer_id"] == a["volunteer_id"] and r["day"] == a["day"])
    items = ", ".join(f"{q} {NAME[r]}" for r, q in a["items"].items() if q)
    order = sorted((c for c in s.centres if np.isfinite(m.km(c.centre_id, d.destination_id))), key=lambda c: m.km(c.centre_id, d.destination_id))
    rank = [c.centre_id for c in order].index(a["centre_id"]) + 1
    sent = defaultdict(int)
    for x in plan.assignments:
        for r, q in x["items"].items():
            sent[x["centre_id"], r] += q
    if rank == 1:
        why = f"{a['centre_id']} is the closest centre by road ({a['direct_road_km']} km)"
    else:
        near = order[0]
        short = [NAME[r] for r in RESOURCES if a["items"].get(r) and sent[near.centre_id, r] >= 0.98 * near.available(r)]
        why = f"{a['centre_id']} is the #{rank} closest centre ({a['direct_road_km']} km); the closest, {near.centre_id} ({m.km(near.centre_id, d.destination_id):.1f} km), " + (
            f"has its available {' and '.join(short)} fully committed in this plan" if short else "is used for other destinations where that lowers total transport")
    prio = {"critical": f"it belongs to the first {cfg['segments']['breaks'][0]:.0%} of this destination's need, which is served first",
            "high": "it lifts this destination above the critical level towards 85% coverage", "normal": "it completes the remaining need",
            "unranked": "this rule-based method does not rank loads"}[a["priority"]]
    n = len({x["shipment_id"] for x in route["stops"]})
    return {"assignment_id": a["assignment_id"], "destination_reason": f"{d.destination_id} ({z.zone_name}) needs {', '.join(f'{d.need[r]} {NAME[r]}' for r in RESOURCES if d.need.get(r))} over {s.horizon_hours} h; {prio}. Zone WVI {z.wvi:.1f}.",
            "centre_reason": why + ".",
            "volunteer_reason": f"{a['volunteer_id']} has a {crew.vehicle.replace('_', ' ')} with {crew.capacity:.0f} units of capacity, is on shift, and carries this load ({a['load_units']:.0f} units) as one of {n} on a {route['km']:.1f} km route on day {a['day']}.",
            "summary": f"{a['centre_id']} is proposed to send {items} to {a['destination_id']} with {a['volunteer_id']}, pickup {a['pickup_time']}, delivery {a['delivery_time']} (estimated, no live traffic). Proposal only: a coordinator must approve it."}


def explain_unmet(plan: Plan, cfg: dict) -> list[dict]:
    """Why demand stays unmet, tested in order: road access, city stock, transport, model trade-off."""
    s = plan.snapshot
    cov = zone_coverage(s, plan.delivered(), cfg)
    unreachable = {n.split(":")[0] for n in plan.notes if "no donation centre reachable" in n}
    cut_off = {d.zone_id for d in s.destinations if d.destination_id in unreachable}
    sent, lost = defaultdict(int), defaultdict(int)
    for a in plan.assignments:
        for r, q in a["items"].items():
            sent[r] += q
    for q in plan.unrouted:
        for r, n in q["items"].items():
            lost[q["zone_id"], r] += n
    out = []
    for _, x in cov[cov.unmet > 0].sort_values("unmet", ascending=False).iterrows():
        avail = sum(c.available(x.resource) for c in s.centres)
        dry = sent[x.resource] >= 0.98 * avail
        blocked = x.zone_id in cut_off
        if blocked:
            why = "no donation centre can reach part of this zone by road"
        elif lost[x.zone_id, x.resource] >= 0.5 * x.unmet:
            why = "loads were allocated but no volunteer could carry them within shifts, opening hours and vehicle limits"
        elif dry:
            why = f"city-wide available {NAME[x.resource]} are fully used ({avail} after the emergency reserve)"
        elif x.unmet <= max(5, 0.02 * x.need):
            why = "rounding and the small coverage tolerance of the transport stage"
        else:
            why = "volunteer transport capacity or destination storage limits what can be allocated"
        out.append({"zone_id": x.zone_id, "resource": x.resource, "unmet": int(x.unmet), "coverage": round(x.coverage, 3),
                    "critical": bool(x.critical), "reason": why})
    return out
