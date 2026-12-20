"""Tests for the WinterGrid Part 4 optimisation engine.

Small hand-checkable cases use a toy street grid; integration cases use the real road graph and Part 3 forecasts.
"""
import copy
import itertools
import json
import sys
from collections import defaultdict
from pathlib import Path

import networkx as nx
import numpy as np
import pytest
from pydantic import ValidationError
from shapely.geometry import shape

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from optimization import OptimizationEngine, PlanInfeasibleError  # noqa: E402
from optimization.allocation.baselines import BASELINES  # noqa: E402
from optimization.allocation.constraints import AllocationProblem  # noqa: E402
from optimization.allocation.fairness import fairness_metrics, gini, zone_coverage  # noqa: E402
from optimization.allocation.solver import place_shelter_beds, reassign_lanes, solve_allocation  # noqa: E402
from optimization.common import RESOURCES, load_ocfg  # noqa: E402
from optimization.planning import verify_plan  # noqa: E402
from optimization.routing.road_graph import RoadGraph  # noqa: E402
from optimization.routing.shortest_path import UnreachableError, shortest_path  # noqa: E402
from optimization.routing.vehicle_routing import VehicleDay, route_day, simulate  # noqa: E402
from optimization.schemas import PlanningSnapshot, ReallocationEvent  # noqa: E402
from optimization.simulation.reallocation import classify, parse_clock  # noqa: E402

CFG = load_ocfg()
OUT = ROOT / CFG["paths"]["outputs"]
STRATEGIES = list(CFG["strategies"])


# ---------------------------------------------------------------------------------------------- toy world
def way(i, pts, **tags):
    return {"id": i, "type": "way", "tags": {"highway": "residential", **tags}, "geometry": [{"lat": a, "lon": b} for a, b in pts]}


def grid_ways(n=5, step=0.01):
    P = [[(25.40 + i * step, 81.80 + j * step) for j in range(n)] for i in range(n)]
    return [way(100 + i, P[i]) for i in range(n)] + [way(200 + j, [P[i][j] for i in range(n)]) for j in range(n)]


def qty(b=0, f=0, w=0):
    return {"blankets": b, "food_packages": f, "warm_clothing": w}


def toy_snapshot(**over):
    def dm(q):
        return {r: {"lower": v * .8, "central": float(v), "upper": v * 1.3} for r, v in q.items()}
    n1, n2 = qty(40, 40, 20), qty(60, 20, 20)
    d = {"issuance_timestamp": "2026-01-12T18:00:00", "plan_start_date": "2026-01-13", "horizon_hours": 48, "demand_mode": "custom",
         "centres": [{"centre_id": "C1", "latitude": 25.40, "longitude": 81.80, "stock": qty(100, 100, 100), "reserved": qty(10)},
                     {"centre_id": "C2", "latitude": 25.44, "longitude": 81.84, "stock": qty(100, 100, 100)}],
         "destinations": [{"destination_id": "D1", "kind": "community_point", "zone_id": "Z1", "latitude": 25.40, "longitude": 81.82, "need": n1, "storage_units": 1000},
                          {"destination_id": "D2", "kind": "shelter", "zone_id": "Z2", "latitude": 25.44, "longitude": 81.82, "need": n2, "storage_units": 1000,
                           "open_min": 0, "close_min": 1440}],
         "volunteers": [{"volunteer_id": v, "latitude": 25.42, "longitude": 81.82, "hours_in_window": 10, "vehicle_type": "car", "capacity_units": 60} for v in ("V1", "V2", "V3")]
         + [{"volunteer_id": "V4", "latitude": 25.42, "longitude": 81.82, "hours_in_window": 10, "vehicle_type": "van", "capacity_units": 120, "status": "assigned"}],
         "zones": [{"zone_id": "Z1", "zone_name": "One", "wvi": 80, "priority_population": 100, "demand": dm(n1), "beds_needed": 10},
                   {"zone_id": "Z2", "zone_name": "Two", "wvi": 40, "priority_population": 50, "demand": dm(n2)}],
         "shelter_beds": [{"shelter_id": "D2", "zone_id": "Z2", "capacity": 8, "occupied": 3}]}
    return PlanningSnapshot.model_validate(copy.deepcopy(d | over)).seal()


@pytest.fixture(scope="module")
def toy():
    return OptimizationEngine(copy.deepcopy(CFG), RoadGraph.from_ways(grid_ways(), CFG["roads"]["speed_kmh"]))


@pytest.fixture(scope="module")
def engine():
    return OptimizationEngine.load()


@pytest.fixture(scope="module")
def plan(engine):
    return engine.optimize(strategy="balanced")


def problem(supply, need, km, **kw):
    """Blanket-only allocation problem."""
    C, D = len(supply), len(need)
    pad = lambda a: np.c_[np.array(a, float), np.zeros((len(a), 2))]  # noqa: E731
    km = np.array(km, float)
    return AllocationProblem([f"C{i}" for i in range(C)], [f"D{i}" for i in range(D)], [f"Z{i}" for i in range(D)], pad(supply), pad(need),
                             np.zeros((D, 3)), np.array(kw.pop("storage", [1e6] * D), float), km, km * 3, np.isfinite(km), np.array([1, .5, .5]),
                             np.array([1, .8, .7]), np.array(kw.pop("wvi", [50] * D), float), **kw)


# ---------------------------------------------------------------------------------------------- roads
def test_shortest_path_matches_brute_force_and_networkx():
    g = RoadGraph.from_ways(grid_ways(3), CFG["roads"]["speed_kmh"])
    G = g.to_networkx()
    for a, b in itertools.product(range(len(g.lat)), repeat=2):
        brute = min(nx.path_weight(G, p, "time_s") for p in nx.all_simple_paths(G, a, b)) if a != b else 0
        r = shortest_path(g, a, b)
        assert r["time_min"] * 60 == pytest.approx(brute) and r["nodes"][0] == a and r["nodes"][-1] == b


def test_real_graph_paths_match_networkx(engine):
    g, G = engine.graph, engine.graph.to_networkx()
    nodes = np.random.default_rng(0).choice(np.flatnonzero(g.main), 4)
    for a, b in zip(nodes[:2], nodes[2:]):
        assert shortest_path(g, int(a), int(b))["time_min"] * 60 == pytest.approx(nx.dijkstra_path_length(G, int(a), int(b), weight="time_s"), rel=1e-5)


def test_oneway_and_access_rules():
    a, b, c = (25.40, 81.80), (25.40, 81.81), (25.41, 81.80)
    g = RoadGraph.from_ways([way(1, [a, b], oneway="yes"), way(2, [b, c], access="private")], CFG["roads"]["speed_kmh"])
    assert shortest_path(g, 0, 1)["distance_km"] == pytest.approx(1.0, abs=.02)
    with pytest.raises(UnreachableError):
        shortest_path(g, 1, 0)
    assert g.stats()["ways_excluded_by_access"] == 1


def test_crossing_without_shared_node_is_not_joined():
    """A flyover crosses in space but has no common OSM node, so it must not become a junction."""
    g = RoadGraph.from_ways([way(1, [(25.40, 81.80), (25.42, 81.80)]), way(2, [(25.41, 81.79), (25.41, 81.81)], bridge="yes")], CFG["roads"]["speed_kmh"])
    with pytest.raises(UnreachableError):
        shortest_path(g, 0, 2)


def test_closing_a_road_creates_a_new_graph():
    g = RoadGraph.from_ways(grid_ways(), CFG["roads"]["speed_kmh"])
    n = len(g.u)
    h = g.without([100])
    assert len(g.u) == n and len(h.u) < n
    assert shortest_path(h, 0, 4)["distance_km"] > shortest_path(g, 0, 4)["distance_km"]


def test_all_facilities_are_routable(engine, plan):
    m = engine.matrix(plan.snapshot)
    assert np.isfinite(m.dist_km).all() and not m.meta["unroutable"]


# ---------------------------------------------------------------------------------------------- allocation
def test_hand_calculated_optimum():
    """C0→D0 1 km, C0→D1 2 km, C1→D0 2 km, C1→D1 9 km. Cheapest full service: C0→D1 and C1→D0 (4 km per pair, not 10)."""
    r = solve_allocation(problem([[10], [10]], [[10], [10]], [[1, 2], [2, 9]]), "balanced", CFG)
    assert r["status"] == "optimal" and r["x"][:, :, 0].tolist() == [[0, 10], [10, 0]]


def test_equity_shares_scarcity_and_max_coverage_does_not_have_to():
    p = problem([[30]], [[20], [40]], [[1, 5]])
    eq = solve_allocation(p, "equity_first", CFG)["x"][0, :, 0]
    assert eq.sum() == 30 and eq.tolist() == [10, 20]
    assert solve_allocation(p, "max_coverage", CFG)["x"][0, :, 0].tolist() == [20, 10]       # same total, shortest haul


def test_vulnerability_priority_serves_higher_wvi_first():
    x = solve_allocation(problem([[20]], [[20], [20]], [[1, 9]], wvi=[10, 90]), "vulnerability_priority", CFG)["x"][0, :, 0]
    assert x[1] > x[0] and x.sum() == 20


def test_storage_and_fleet_limits_bind():
    assert solve_allocation(problem([[50]], [[40]], [[1]], storage=[15]), "balanced", CFG)["x"].sum() == 15
    p = problem([[50]], [[40]], [[1]])
    p.fleet_capacity_minutes = 10 * p.cycle_minutes(CFG)[0, 0]
    assert solve_allocation(p, "balanced", CFG)["x"].sum() == 10


def test_lane_reassignment_keeps_totals_and_never_costs_more():
    rng = np.random.default_rng(1)
    for _ in range(20):
        p = problem(rng.integers(20, 60, (3, 1)), rng.integers(5, 30, (5, 1)), rng.uniform(1, 20, (3, 5)))
        x = BASELINES["fcfs"](p)
        y = reassign_lanes(p, x, CFG)
        assert (x.sum(0) == y.sum(0)).all() and (y.sum(1) <= p.supply).all()
        assert (y[:, :, 0] * p.km).sum() <= (x[:, :, 0] * p.km).sum() + 1e-9


def test_unreachable_infeasible_and_zero_time_limit():
    r = solve_allocation(problem([[10]], [[10]], [[np.inf]]), "balanced", CFG)
    assert r["status"] == "infeasible" and r["x"].sum() == 0
    rng = np.random.default_rng(0)                                    # large and scarce: cannot be solved in no time
    p = problem(rng.integers(50, 90, (12, 1)), rng.integers(10, 60, (50, 1)), rng.uniform(1, 20, (12, 50)))
    r = solve_allocation(p, "equity_first", CFG, time_limit_s=0)
    assert r["status"] in ("feasible_limit_reached", "fallback_greedy") and r["x"].sum() > 0
    assert (r["x"].sum(1) <= p.supply).all() and (r["x"].sum(0) <= p.need).all() and (r["x"] >= 0).all()
    with pytest.raises(ValueError):
        solve_allocation(problem([[1]], [[1]], [[1]]), "nope", CFG)


def test_time_limited_plan_is_still_verified(engine):
    p = engine.optimize(demand_mode="conservative", strategy="equity_first", time_limit_s=0.001)
    assert p.solver["allocation_status"] in ("feasible_limit_reached", "fallback_greedy") and p.assignments and p.metrics["verified_feasible"]


def test_shelter_bed_capacity_and_distance():
    r = place_shelter_beds([("Z1", 10), ("Z2", 5)], [("S1", 8), ("S2", 4)], np.array([[1., 20.], [2., 3.]]), 10)
    used = defaultdict(int)
    for q in r["placements"]:
        used[q["shelter_id"]] += q["people"]
        assert q["road_km"] <= 10
    assert r["placed"] == 12 and r["unplaced"] == 3 and used["S1"] <= 8 and used["S2"] <= 4


# ---------------------------------------------------------------------------------------------- routing
def test_simulated_route_rules(toy):
    s = toy_snapshot()
    m, hours = toy.matrix(s), {"C1": [(480, 1200)], "C2": [(480, 1200)], "D1": [(480, 1200)], "D2": [(0, 1440)]}
    v = VehicleDay("V1", "V1", "V1", "car", 60, 480, 1200, 480, 100)
    a = {"shipment_id": "a", "centre_id": "C1", "destination_id": "D1", "load_units": 40.0}
    ok = simulate(v, [("pickup", a), ("delivery", a)], m, hours, CFG)
    assert ok["km"] == pytest.approx(m.km("V1", "C1") + m.km("C1", "D1") + m.km("D1", "V1"), abs=.01)
    assert simulate(v, [("delivery", a), ("pickup", a)], m, hours, CFG) is None                        # delivery first
    b = {**a, "shipment_id": "b"}
    assert simulate(v, [("pickup", a), ("pickup", b), ("delivery", a), ("delivery", b)], m, hours, CFG) is None   # 80 > 60 units
    assert simulate(VehicleDay("V1", "V1", "V1", "car", 60, 480, 1200, 480, 1), [("pickup", a), ("delivery", a)], m, hours, CFG) is None   # 1 km limit
    assert simulate(v, [("pickup", a), ("delivery", a)], m, hours | {"D1": [(0, 300)]}, CFG) is None       # closed


def test_router_and_greedy_fallback(toy):
    s = toy_snapshot()
    m, hours = toy.matrix(s), {k: [(480, 1200)] for k in ("C1", "C2", "D1", "D2")}
    ships = [{"shipment_id": f"s{i}", "centre_id": c, "destination_id": d, "load_units": 30.0, "value": 1.0} for i, (c, d) in enumerate([("C1", "D1"), ("C1", "D1"), ("C2", "D2")])]
    fleet = [VehicleDay(v, v, v, "car", 60, 480, 1200, 480, 100) for v in ("V1", "V2")]
    for limit, expect in ((10, "feasible"), (0, "fallback")):
        r, info = route_day(ships, fleet, m, hours, CFG, limit)
        assert info["status"].startswith(expect) and sorted(x["shipment_id"] for q in r for x in q["stops"]) == sorted([f"s{i}" for i in range(3)] * 2)


# ---------------------------------------------------------------------------------------------- toy plans
@pytest.mark.parametrize("method", STRATEGIES + list(BASELINES))
def test_every_method_gives_a_feasible_toy_plan(toy, method):
    s = toy_snapshot()
    p = toy.optimize(strategy=method, snapshot=s) if method in STRATEGIES else toy.run_baseline(method, s)
    assert verify_plan(p, toy.matrix(s), toy.cfg) == []
    assert "V4" not in {a["volunteer_id"] for a in p.assignments}                                     # already assigned elsewhere
    if method in STRATEGIES:
        assert p.metrics["coverage"] == 1.0


def test_reserved_stock_and_emergency_reserve_are_unavailable(toy):
    s = toy_snapshot()
    d = s.model_dump(exclude={"snapshot_id"})
    d["centres"] = [dict(d["centres"][0], stock=qty(50), reserved=qty(30), emergency_reserve=qty(5))]
    p = toy.optimize(snapshot=d)
    assert sum(a["items"]["blankets"] for a in p.assignments) == 15
    assert sum(a["items"]["blankets"] for a in toy.optimize(snapshot=d, use_emergency_reserve=True).assignments) == 20


def test_partial_plan_when_short_and_empty_plan_without_volunteers(toy):
    d = toy_snapshot().model_dump(exclude={"snapshot_id"})
    none = toy.optimize(snapshot=dict(d, volunteers=[v for v in d["volunteers"] if v["volunteer_id"] == "V4"]))
    assert none.assignments == [] and none.metrics["total_unmet"] == none.metrics["total_need"]
    assert any("partial plan" in n for n in none.notes) and any("WARNING" in n for n in none.notes)


def test_unreachable_destination_is_reported_not_faked(toy):
    d = toy_snapshot().model_dump(exclude={"snapshot_id"})
    d["destinations"][0]["latitude"] = 25.9
    p = toy.optimize(snapshot=d)
    assert "D1" not in {a["destination_id"] for a in p.assignments} and any(n.startswith("D1: no donation centre") for n in p.notes)
    assert {u["reason"] for u in toy.explain_unmet(p) if u["zone_id"] == "Z1"} == {"no donation centre can reach part of this zone by road"}
    with pytest.raises(UnreachableError):
        toy.route_between(p.snapshot, "C1", "D1")


@pytest.mark.parametrize("tamper,word", [
    (lambda p: p.assignments[0]["items"].update(blankets=10_000), "over-allocated"),
    (lambda p: p.assignments.append(p.assignments[0]), "assigned twice"),
    (lambda p: p.routes[0]["stops"].reverse(), "before pickup"),
    (lambda p: setattr(p.crews[[c.volunteer_id for c in p.crews].index(p.routes[0]["volunteer_id"])], "capacity", 1), "overloaded"),
    (lambda p: p.routes.append(p.routes[0]), "overlapping"),
    (lambda p: [setattr(v, "status", "inactive") for v in p.snapshot.volunteers], "not available"),
    (lambda p: [x.update(start_min=x["start_min"] - 400, end_min=x["end_min"] - 400) for x in p.routes[0]["stops"]], "closed"),
])
def test_verifier_catches_each_violation(toy, tamper, word):
    p = copy.deepcopy(toy.optimize(snapshot=toy_snapshot()))
    tamper(p)
    assert any(word in e for e in verify_plan(p, toy.matrix(p.snapshot), toy.cfg))


def test_infeasible_plan_is_never_returned(toy, monkeypatch):
    import optimization.engine as E
    monkeypatch.setattr(E, "verify_plan", lambda *a: ["broken"])
    with pytest.raises(PlanInfeasibleError):
        toy.optimize(snapshot=toy_snapshot())


def test_input_validation():
    d = toy_snapshot().model_dump()
    for bad in ({"horizon_hours": 36}, {"centres": [dict(d["centres"][0], stock=qty(-1))]}, {"centres": [dict(d["centres"][0], reserved=qty(101))]},
                {"volunteers": d["volunteers"][:1] * 2}, {"zones": d["zones"][:1]}):
        with pytest.raises(ValidationError):
            PlanningSnapshot.model_validate({**d, **bad})
    with pytest.raises(ValidationError):
        ReallocationEvent(type="volunteer_cancelled")
    with pytest.raises(ValueError):
        parse_clock("25:00")


def test_fairness_hand_calculation():
    s = toy_snapshot()
    cov = zone_coverage(s, {("D1", "blankets"): 20, ("D2", "blankets"): 60, ("D2", "food_packages"): 99}, CFG).set_index(["zone_id", "resource"])
    assert cov.loc[("Z1", "blankets"), "coverage"] == .5 and cov.loc[("Z2", "food_packages"), "delivered"] == 20   # surplus is not coverage
    f = fairness_metrics(cov.reset_index(), CFG)
    assert f["min_zone_coverage"] == pytest.approx(.5 / 2.5) and f["mean_zone_coverage"] == pytest.approx((.2 + 1.8 / 2.5) / 2)
    assert f["coverage_disparity"] == pytest.approx(1.8 / 2.5 - .2) and f["total_unmet"] == 200 - 100 and f["critical_zone_resource_pairs"] == 4
    assert gini([1, 1, 1]) == pytest.approx(0) and gini([0, 0, 3]) == pytest.approx(2 / 3)


# ---------------------------------------------------------------------------------------------- real plan
def test_plan_respects_all_constraints(engine, plan):
    assert verify_plan(plan, engine.matrix(plan.snapshot), engine.cfg) == [] and plan.metrics["verified_feasible"]
    for a in plan.assignments:
        assert a["pickup_min"] < a["delivery_min"] and all(isinstance(q, int) and q >= 0 for q in a["items"].values())


def test_inventory_conservation(plan):
    sent = defaultdict(int)
    for a in plan.assignments:
        for r, q in a["items"].items():
            sent[a["centre_id"], r] += q
    for c in plan.snapshot.centres:
        for r in RESOURCES:
            left = c.stock[r] + c.incoming.get(r, 0) - c.reserved.get(r, 0) - c.emergency_reserve.get(r, 0) - sent[c.centre_id, r]
            assert left >= 0
    for r in RESOURCES:
        assert sum(v for (c, k), v in sent.items() if k == r) == sum(v for (d, k), v in plan.delivered().items() if k == r) == plan.metrics["allocated_by_resource"][r]


def test_horizons_use_daily_demand_once(engine):
    need = {h: sum(d.need["food_packages"] for d in engine.build_snapshot(horizon=h).destinations) for h in (24, 48, 72)}
    f, _ = engine.fe._forecast_df(None, (24, 48, 72))[0], None
    total = f[f.resource == "food_packages"].groupby("horizon").point.sum()
    assert need[24] < need[48] < need[72]
    assert need[72] == pytest.approx(total.sum(), rel=.01) and need[24] == pytest.approx(total.iloc[0], rel=.03)
    with pytest.raises(ValueError):
        engine.build_snapshot(horizon=36)


def test_conservative_mode_plans_for_more_demand(engine):
    a, b = (engine.build_snapshot(demand_mode=m) for m in ("expected", "conservative"))
    need = lambda s: sum(sum(d.need.values()) for d in s.destinations)  # noqa: E731
    assert need(b) > need(a) and a.snapshot_id != b.snapshot_id


def test_plan_is_reproducible(engine, plan):
    again = engine.optimize(strategy="balanced")
    assert again.plan_id == plan.plan_id and again.assignments == plan.assignments


def test_plan_is_valid_json_and_marked_as_proposal(plan):
    d = json.loads(json.dumps(plan.to_dict(include_snapshot=True), allow_nan=False))
    assert d["requires_human_approval"] and d["status"] == "proposed" and {a["status"] for a in d["assignments"]} == {"proposed"}
    assert PlanningSnapshot.model_validate(d["snapshot"]).snapshot_id == plan.snapshot.snapshot_id


def test_geojson_layers_follow_roads(engine, plan):
    L = engine.export_geojson(plan)
    json.dumps(L, allow_nan=False)
    assert len(L["optimized_coverage"]["features"]) == len(plan.snapshot.zones)
    assert all(shape(f["geometry"]).is_valid for f in L["optimized_coverage"]["features"])
    verts = {(round(float(b), 7), round(float(a), 7)) for a, b in zip(engine.graph.lat, engine.graph.lon)}
    for f in L["route_network"]["features"]:
        assert all(tuple(c) in verts for c in f["geometry"]["coordinates"])
        km = sum(111.195 * np.hypot(y2 - y1, (x2 - x1) * np.cos(np.radians(y1))) for (x1, y1), (x2, y2) in itertools.pairwise(f["geometry"]["coordinates"]))
        assert km == pytest.approx(f["properties"]["road_km"], rel=.01, abs=.05)
    assert {f["properties"]["kind"] for f in L["facilities"]["features"]} == {"donation_centre", "shelter", "community_point", "volunteer_start"}


def test_explanations_name_real_facts(engine, plan):
    d = engine.get_assignment_details(plan.plan_id)
    assert len(d) == len(plan.assignments)
    for a in d[:20]:
        assert a["volunteer_id"] in a["explanation"]["summary"] and "approve" in a["explanation"]["summary"] and a["centre_id"] in a["explanation"]["centre_reason"]
    with pytest.raises(KeyError):
        engine.get_assignment_details("PLAN-missing")


# ---------------------------------------------------------------------------------------------- reallocation
def test_reallocation_preserves_history_and_original(engine, plan):
    snap, before = plan.snapshot.model_dump(), copy.deepcopy(plan.assignments)
    v = max({a["volunteer_id"] for a in plan.assignments}, key=lambda v: sum(a["volunteer_id"] == v for a in plan.assignments))
    new = engine.reoptimize(plan, {"type": "volunteer_cancelled", "volunteer_id": v, "at": "D1 12:00"})
    assert plan.snapshot.model_dump() == snap and plan.assignments == before
    state, old, now = classify(plan, 720), {a["shipment_id"]: a for a in before}, {a["shipment_id"]: a for a in new.assignments}
    keys = ("volunteer_id", "items", "pickup_min", "delivery_min", "destination_id")
    for k, st in state.items():
        if st != "proposed":                                                             # completed and in transit: untouched, counted once
            assert all(now[k][x] == old[k][x] for x in keys) and now[k]["status"] == st
    assert not [a for a in new.assignments if a["volunteer_id"] == v and a["status"] == "proposed"]
    ch = engine.change_summary(new)
    assert ch["unchanged"] + ch["modified"] + ch["cancelled"] == len(before) and new.version == 2 and new.parent_plan_id == plan.plan_id
    assert ch["unchanged"] > ch["modified"]


def test_in_transit_goods_need_confirmation(engine, plan):
    a = next(a for a in plan.assignments if a["pickup_min"] < 600 < a["delivery_min"])
    new = engine.reoptimize(plan, {"type": "volunteer_cancelled", "volunteer_id": a["volunteer_id"], "at": "D1 10:00"})
    assert a["shipment_id"] in {c["shipment_id"] for c in engine.change_summary(new)["requires_confirmation"]}
    assert next(b for b in new.assignments if b["shipment_id"] == a["shipment_id"])["volunteer_id"] == a["volunteer_id"]


def test_every_demo_event_yields_a_verified_plan(engine, plan):
    from optimization.simulation.scenarios import demo_events
    evs = demo_events(engine, plan)
    assert len({e["type"] for e in evs}) == 9
    for e in evs:
        new = engine.reoptimize(plan, e)                                                  # raises if any constraint is broken
        ids = [a["shipment_id"] for a in new.assignments]
        assert len(ids) == len(set(ids))


def test_road_closure_is_avoided_and_driven_legs_keep_their_distance(engine, plan):
    from optimization.simulation.scenarios import demo_events
    e = next(e for e in demo_events(engine, plan) if e["type"] == "road_closed")
    new = engine.reoptimize(plan, e)
    old = {(r["volunteer_id"], r["day"]): r for r in plan.routes}
    for r in new.routes:
        loc = r["start"]
        for i, x in enumerate(r["stops"]):
            if x["start_min"] < 720:
                assert x["leg_km"] == old[r["volunteer_id"], r["day"]]["stops"][i]["leg_km"]
            elif loc != x["location"] and not r.get("needs_confirmation"):
                assert not set(e["osm_way_ids"]) & set(engine.route_between(new.snapshot, loc, x["location"])["osm_ways"])
            loc = x["location"]


def test_chained_events_and_bad_events(engine, plan):
    p2 = engine.reoptimize(plan, {"type": "donation_to_centre", "centre_id": "DC10", "quantities": {"blankets": 500}, "at": "D1 12:00"})
    p3 = engine.reoptimize(p2, {"type": "demand_surge", "demand_factor": 1.1, "at": "D2 09:00"})
    assert p3.version == 3 and p3.parent_plan_id == p2.plan_id
    for bad in ({"type": "volunteer_cancelled", "volunteer_id": "V999"}, {"type": "centre_inventory_loss", "centre_id": "DC99", "quantities": {"blankets": 1}},
                {"type": "demand_surge", "demand_factor": 1.1, "at": "D3 23:59:00"}):
        with pytest.raises(ValueError):
            engine.reoptimize(plan, bad)


# ---------------------------------------------------------------------------------------------- saved outputs
def test_saved_outputs_are_consistent():
    import pandas as pd
    names = ["allocation_plan.csv", "volunteer_assignments.csv", "route_summary.csv", "remaining_shortages.csv", "baseline_comparison.csv", "scenario_results.csv", "fairness_metrics.csv"]
    T = {n: pd.read_csv(OUT / n) for n in names}
    assert T["allocation_plan.csv"].blankets.sum() == T["volunteer_assignments.csv"].blankets.sum()
    r = T["scenario_results.csv"]
    assert r.verified_feasible.all() and len(r) == len(CFG["scenarios"]) * 8
    assert np.allclose(r.total_delivered + r.total_unmet, r.total_need)
    assert (r.groupby("scenario_id").total_need.nunique() == 1).all()                      # all methods saw identical demand
    for n in ("route_network.geojson", "optimized_coverage.geojson", "facilities.geojson", "reallocation_events.json", "optimization_metrics.json"):
        json.loads((OUT / n).read_text())
