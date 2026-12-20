"""Reproducible demonstration scenarios. All operational data are synthetic; cold wave, shortage and events are HYPOTHETICAL."""
from __future__ import annotations

from collections import Counter, defaultdict

from ..allocation.baselines import BASELINES
from ..planning import Plan


def scenario_inputs(engine, sc: dict) -> tuple[dict, dict]:
    """(snapshot arguments, coverage_before arguments) for a scenario from the config."""
    fc = None
    if sc.get("forecast_scenario"):
        fc = engine.fe.simulate_scenario(sc["forecast_scenario"])["_frames"]["forecast"]
    inv = sc.get("inventory_factor", 1.0)
    return ({"forecasts": fc, "inventory_factor": inv, "demand_mode": sc.get("demand_mode", "expected"), "scenario_id": sc["id"]},
            {"forecasts": fc, "inventory_factor": inv})


def run_scenario(engine, sc: dict) -> dict[str, Plan]:
    """Every baseline and strategy on one shared snapshot."""
    snap = engine.build_snapshot(**scenario_inputs(engine, sc)[0])
    return {b: engine.run_baseline(b, snap) for b in BASELINES} | {s: engine.optimize(strategy=s, snapshot=snap) for s in engine.cfg["strategies"]}


def demo_events(engine, plan: Plan) -> list[dict]:
    """Eight events derived deterministically from a plan, so each one actually touches it."""
    at = "D1 12:00"
    load, per_dest = Counter(), defaultdict(int)
    for a in plan.assignments:
        if a["delivery_min"] > 720:
            load[a["volunteer_id"]] += a["load_units"]
            per_dest[a["destination_id"]] += a["items"]["food_packages"]
    vols = [v for v, _ in sorted(load.items(), key=lambda t: (-t[1], t[0]))[:4]]
    shelters = [d for d in plan.snapshot.destinations if d.kind == "shelter"]
    late = sorted((d for d in shelters if per_dest[d.destination_id]), key=lambda d: (-per_dest[d.destination_id], d.destination_id))
    target = late[0].destination_id
    sent = Counter()
    for a in plan.assignments:
        if a["pickup_min"] > 720:
            sent[a["centre_id"]] += a["items"]["blankets"]
    centre = sorted(sent.items(), key=lambda t: (-t[1], t[0]))[0][0]
    stock = next(c for c in plan.snapshot.centres if c.centre_id == centre).available("blankets")
    ways: Counter = Counter()
    for r in plan.routes:
        seq = [r["start"]] + [x["location"] for x in r["stops"]]
        for a, b, x in zip(seq, seq[1:], r["stops"]):
            if x["start_min"] > 720 and a != b:
                ways.update(set(engine.route_between(plan.snapshot, a, b)["osm_ways"]))
    way = sorted(ways.items(), key=lambda t: (-t[1], t[0]))[0][0]
    need = next(d for d in shelters if d.destination_id == target).need
    busy = max(plan.snapshot.shelter_beds, key=lambda b: (b.capacity - b.occupied, b.shelter_id)).shelter_id
    return [
        {"type": "volunteer_cancelled", "volunteer_ids": vols, "at": at},
        {"type": "shelter_request_decrease", "destination_id": target, "quantities": {r: q // 2 for r, q in need.items()}, "at": at},
        {"type": "shelter_request_increase", "destination_id": target, "quantities": {"blankets": 120, "food_packages": 200}, "at": at},
        {"type": "donation_to_shelter", "destination_id": target, "quantities": {"food_packages": need["food_packages"] // 3}, "at": at},
        {"type": "donation_to_centre", "centre_id": "DC10", "quantities": {"blankets": 500}, "at": at},
        {"type": "centre_inventory_loss", "centre_id": centre, "quantities": {"blankets": stock // 2}, "at": at},
        {"type": "road_closed", "osm_way_ids": [int(way)], "at": at},
        {"type": "shelter_full", "destination_id": busy, "at": at},
        {"type": "demand_surge", "demand_factor": 1.25, "at": at},
    ]
