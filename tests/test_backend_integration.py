"""Real engines, real transactions, real worker code: job → plan → approval → deliveries → event → reallocation."""
import json

import pytest
from conftest import C, OP, all_conserved, ctx, settle


@pytest.fixture(scope="module")
def plan(app, api):
    q = {"horizon": 24, "demand_source": "requests_only", "strategy": "balanced", "include_baselines": True}
    before = app.state.inventory([c["centre_id"] for c in app.state.all("CENTRE")])
    j = api(C, "POST", "/optimization/jobs", q, key="integration-1", expect=202).json()["job_id"]
    settle(app)
    d = api(C, "GET", f"/optimization/jobs/{j}").json()
    assert d["status"] == "completed", d.get("error")
    assert app.state.inventory([c["centre_id"] for c in app.state.all("CENTRE")]) == before      # a proposal consumes nothing
    return d["result"]["plan_id"]


def walk(api, path):
    out, cur = [], None
    while True:
        p = api(C, "GET", path + (f"&cursor={cur}" if cur else ""), expect=200).json()
        out, cur = out + p["items"], p["next_cursor"]
        if not cur:
            return out


def test_plan_payloads(api, plan):
    p = api(C, "GET", f"/plans/{plan}", expect=200).json()
    assert p["status"] == "pending_approval" and p["summary"]["total_delivered"] > 0 and p["summary"]["verified_feasible"] is not False and p["stale_reasons"] == []
    c = api(C, "GET", f"/plans/{plan}/comparison", expect=200).json()
    assert set(c["baselines"]) == {"fcfs", "nearest_centre", "proportional", "greedy_vulnerability"}
    for layer, kind in (("route_network", "LineString"), ("optimized_coverage", "Polygon"), ("facilities", "Point")):
        g = api(C, "GET", f"/plans/{plan}/routes?layer={layer}", expect=200).json()["geojson"]
        assert {f["geometry"]["type"] for f in g["features"]} == {kind}
    assert "optimization_completed" in [n["type"] for n in api(C, "GET", "/notifications").json()["items"]]


def test_full_operation_with_reallocation(api, app, plan):
    p = api(C, "POST", f"/plans/{plan}/approve", expect=200).json()
    inv = app.state.inventory([c["centre_id"] for c in app.state.all("CENTRE")])
    assert sum(i["reserved"] for b in inv.values() for i in b.values()) == p["summary"]["total_delivered"]
    pool = walk(api, "/assignments/available?limit=40")
    assert len(pool) == p["summary"]["assignments"]
    settle(app)
    pool.sort(key=lambda a: a["pickup_min"])
    done, moving = pool[0], next(a for a in pool[1:] if a["destination_id"] != pool[0]["destination_id"])
    for a in (done, moving):
        v = f"dev-volunteer-{a['planned_volunteer_id']}"
        api(v, "POST", f"/assignments/{a['assignment_id']}/claim", expect=200)
        api(f"dev-operator-{a['centre_id']}", "POST", f"/assignments/{a['assignment_id']}/pickup", expect=200)
    assert api(v, "GET", "/volunteers/me/routes", expect=200).json()["geojson"]["features"]
    api(f"dev-shelter-{done['destination_id']}", "POST", f"/assignments/{done['assignment_id']}/deliver", expect=200)

    # A shelter that still waits for deliveries receives goods from elsewhere.
    sid = next(a["destination_id"] for a in pool if a["destination_id"] not in (done["destination_id"], moving["destination_id"]) and a["items"].get("blankets", 0) >= 5)
    q = next(x for x in app.state.requests(sid) if x["resource"] == "blankets")
    api(f"dev-shelter-{sid}", "PATCH", f"/requests/{q['request_id']}", {"expected_version": q["version"], "received_elsewhere": q["outstanding_quantity"]}, expect=200)
    frozen = {a["assignment_id"]: a["status"] for a in app.state.assignments(plan)}
    settle(app)
    assert {a["assignment_id"]: a["status"] for a in app.state.assignments(plan)} == frozen       # nothing moves before approval
    prop = api(C, "GET", "/reallocation/proposals", expect=200).json()["items"]
    assert len(prop) == 1 and prop[0]["parent_plan_id"] == plan
    pid = prop[0]["plan_id"]
    ch = api(C, "GET", f"/reallocation/proposals/{pid}", expect=200).json()["changes"]
    assert ch["counts"]["completed_preserved"] == 1 and ch["counts"]["in_transit_preserved"] == 1 and ch["counts"]["cancelled"] >= 1
    touched = {x["shipment_id"] for k in ("cancelled", "modified", "new") for x in ch[k]}
    assert not {done["shipment_id"], moving["shipment_id"]} & touched
    api(OP, "POST", f"/reallocation/proposals/{pid}/approve", expect=403)
    api(C, "POST", f"/plans/{pid}/approve", expect=409)
    assert api(C, "POST", f"/reallocation/proposals/{pid}/approve", expect=200).json()["status"] == "approved"
    assert api(C, "GET", f"/plans/{plan}").json()["status"] == "superseded"
    now = {a["shipment_id"]: a["status"] for a in app.state.assignments(plan)}
    assert now[done["shipment_id"]] == "delivered" and now[moving["shipment_id"]] == "pickup_confirmed" and "proposed" not in now.values()
    assert all(now[x["shipment_id"]] == "cancelled" for x in ch["cancelled"]) and all(now[x["shipment_id"]] == "available" for x in ch["new"])
    api(f"dev-shelter-{moving['destination_id']}", "POST", f"/assignments/{moving['assignment_id']}/deliver", expect=200)
    live = [a for a in app.state.assignments(plan) if a["status"] in ("available", "claimed")]
    inv = app.state.inventory([c["centre_id"] for c in app.state.all("CENTRE")])
    assert sum(i["reserved"] for b in inv.values() for i in b.values()) == sum(sum(a["items"].values()) for a in live)
    assert all_conserved(app)


def test_second_revision_after_stock_loss(api, app, plan):
    """Promised goods are destroyed: the revision releases loads and the loss is written off from them."""
    root = app.store.get(f"ROOT#{plan}")
    centre = max((c["centre_id"] for c in app.state.all("CENTRE")), key=lambda c: app.store.get(f"CENTRE#{c}", "INV#blankets")["reserved"])
    i = app.store.get(f"CENTRE#{centre}", "INV#blankets")
    api(f"dev-operator-{centre}", "PATCH", f"/centres/{centre}/inventory", {"resource": "blankets", "action": "report_loss", "quantity": i["available"] + 20, "reason": "roof collapsed"}, expect=200)
    settle(app)
    prop = api(C, "GET", "/reallocation/proposals").json()["items"]
    assert prop and prop[0]["parent_plan_id"] == root["plan_id"]
    api(C, "POST", f"/reallocation/proposals/{prop[0]['plan_id']}/approve", expect=200)
    settle(app)
    k = app.store.get(f"CENTRE#{centre}", "INV#blankets")
    assert k["pending_loss"] == 0 and k["written_off"] >= i["available"] + 20 and all_conserved(app)


def test_failed_revision_restores_the_current_plan(api, app, plan):
    root = app.store.get(f"ROOT#{plan}")
    a = next(x for x in app.state.assignments(plan) if x["status"] == "available")
    app.assignments.cancel(ctx(), a["assignment_id"], reason="centre closed early")
    r = api(C, "POST", "/reallocation/jobs", {"reason": "Please rebalance"}, expect=202).json()["items"][0]
    settle(app)
    j = api(C, "GET", f"/optimization/jobs/{r['job_id']}").json()
    assert j["status"] == "completed", j
    pid = j["result"]["plan_id"]
    if not pid:
        pytest.skip("the engine found no better plan for this change")
    before = {x["shipment_id"]: (x["status"], x.get("volunteer_id")) for x in app.state.assignments(plan)}
    inv = [(i["available"], i["reserved"]) for b in app.state.inventory([c["centre_id"] for c in app.state.all("CENTRE")]).values() for i in b.values()]
    n = len(app.plans.batches(app.blobs.get(app.plans.get(pid)["changes_key"])))

    def boom(stage):                                       # the last step fails with a conflict
        if stage == f"batch:{n - 1}":
            from backend.app.errors import Conflict
            raise Conflict("simulated")
    app.plans.fault = boom
    try:
        e = api(C, "POST", f"/reallocation/proposals/{pid}/approve", expect=409).json()["error"]
    finally:
        app.plans.fault = None
    assert e["code"] == "PLAN_RESERVATION_FAILED"
    after = {x["shipment_id"]: (x["status"], x.get("volunteer_id")) for x in app.state.assignments(plan)}
    assert {k: after[k] for k in before} == before and all(after[k][0] == "cancelled" for k in after.keys() - before.keys())
    assert [(i["available"], i["reserved"]) for b in app.state.inventory([c["centre_id"] for c in app.state.all("CENTRE")]).values() for i in b.values()] == inv
    r2 = app.store.get(f"ROOT#{plan}")
    assert r2["plan_id"] == root["plan_id"] and r2["status"] == "active"


def test_no_result_claims_real_impact(api, plan):
    p = api(C, "GET", f"/plans/{plan}").json()
    assert p["data_status"] == "simulation_based" and "Simulation" in p["label"]
    assert "synthetic" in json.dumps(api(C, "GET", "/overview").json()["note"]).lower()
