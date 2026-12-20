"""Applies one event to a COPY of a planning snapshot."""
from __future__ import annotations

from ..common import RESOURCES
from ..schemas import PlanningSnapshot, ReallocationEvent


def apply_event(s: PlanningSnapshot, e: ReallocationEvent, plan=None, status: dict | None = None) -> tuple[PlanningSnapshot, list[str], list[str]]:
    """Returns (new snapshot, notes, cancelled volunteer ids)."""
    n, notes, gone = s.model_copy(deep=True), [], []
    centre = {c.centre_id: c for c in n.centres}
    dest = {d.destination_id: d for d in n.destinations}
    if e.centre_id and e.centre_id not in centre:
        raise ValueError(f"unknown centre {e.centre_id!r}")
    if e.destination_id and e.destination_id not in dest:
        raise ValueError(f"unknown destination {e.destination_id!r}")
    if e.type == "volunteer_cancelled":
        gone = sorted({*e.volunteer_ids, *([e.volunteer_id] if e.volunteer_id else [])})
        vols = {v.volunteer_id: v for v in n.volunteers}
        for v in gone:
            if v not in vols:
                raise ValueError(f"unknown volunteer {v!r}")
            vols[v].status = "cancelled"
    elif e.type == "centre_inventory_loss":
        c = centre[e.centre_id]
        for r, q in e.quantities.items():
            lost = min(q, c.stock.get(r, 0))
            c.stock[r] = c.stock.get(r, 0) - lost
            c.reserved[r] = min(c.reserved.get(r, 0), c.stock[r] + c.incoming.get(r, 0))
            if lost < q:
                notes.append(f"{e.centre_id}: only {lost} {r} were in stock to lose")
    elif e.type == "donation_to_centre":
        for r, q in e.quantities.items():
            centre[e.centre_id].incoming[r] = centre[e.centre_id].incoming.get(r, 0) + q
    elif e.type in ("donation_to_shelter", "shelter_request_decrease"):
        d = dest[e.destination_id]
        for r, q in e.quantities.items():
            if q > d.need.get(r, 0):
                notes.append(f"{e.destination_id}: {q - d.need.get(r, 0)} {r} beyond its need remain there as local surplus (not redistributed automatically)")
            d.need[r] = max(0, d.need.get(r, 0) - q)
    elif e.type == "shelter_request_increase":
        d = dest[e.destination_id]
        for r, q in e.quantities.items():
            d.need[r] = d.need.get(r, 0) + q
            d.verified_request[r] = d.verified_request.get(r, 0) + q
    elif e.type == "shelter_full":
        beds = [b for b in n.shelter_beds if b.shelter_id == e.destination_id]
        if not beds:
            raise ValueError(f"{e.destination_id} has no beds")
        for b in beds:
            notes.append(f"{b.shelter_id}: no further placements; capacity for this plan {b.capacity} → {b.occupied} (current residents)")
            b.capacity = b.occupied
    elif e.type == "road_closed":
        n.closed_ways = sorted({*n.closed_ways, *e.osm_way_ids})
    elif e.type == "demand_surge":
        for d in n.destinations:
            d.need = {r: int(round(q * e.demand_factor)) for r, q in d.need.items()}
        for z in n.zones:
            z.beds_needed = int(round(z.beds_needed * e.demand_factor))
            z.demand = {r: {k: v * e.demand_factor for k, v in q.items()} for r, q in z.demand.items()}
        notes.append(f"HYPOTHETICAL uniform demand factor ×{e.demand_factor}")
    assert all(q >= 0 for d in n.destinations for q in d.need.values()) and set(RESOURCES)
    return n.seal(), notes, gone
