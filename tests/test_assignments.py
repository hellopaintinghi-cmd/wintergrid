import pytest
from conftest import C, SH, all_conserved, ledger, mini_plan, settle
from test_concurrency import race

from backend.app.repositories.store import Tx
from backend.app.services.core import Ctx, in_minutes

V = "dev-volunteer-V002"


def vol(app, n=0):
    """Available volunteers with at least a car."""
    v = [x for x in app.state.all("VOLUNTEER") if x["status"] == "available" and x["vehicle_capacity_units"] >= 20]
    return v[n]["volunteer_id"]


def act(app, v):
    return Ctx(f"dev-volunteer-{v}", "volunteer", volunteer_id=v)


@pytest.fixture
def load(app, api):
    """One approved plan with three loads, all suggested to a volunteer."""
    v = vol(app)
    pid = mini_plan(app, volunteer=v)
    api(C, "POST", f"/plans/{pid}/approve", expect=200)
    settle(app)
    yield pid, v
    for a in app.state.assignments(pid):
        if a["status"] in ("available", "claimed"):
            api(C, "POST", f"/assignments/{a['assignment_id']}/cancel", {"reason": "cleanup"}, expect=200)


def test_full_delivery_with_codes(api, app, load):
    pid, v = load
    u, aid, a0 = f"dev-volunteer-{v}", f"{pid}.S0000", ledger(app)
    need = lambda: next(q for q in api(SH, "GET", "/shelters/SH01").json()["requests"] if q["resource"] == "blankets")["outstanding_quantity"]  # noqa: E731
    n0 = need()
    r = api(u, "POST", f"/assignments/{aid}/claim", expect=200).json()
    assert "pickup_code" not in r and "delivery_code" not in r
    pick = next(x for x in api("dev-operator-DC01", "GET", "/centres/DC01/assignments").json()["items"] if x["assignment_id"] == aid)
    drop = next(x for x in api(SH, "GET", "/shelters/SH01/deliveries").json()["items"] if x["assignment_id"] == aid)
    assert "delivery_code" not in pick and "pickup_code" not in drop
    assert api(u, "POST", f"/assignments/{aid}/deliver", expect=409).json()["error"]["code"] == "INVALID_TRANSITION"       # before pickup
    assert api(u, "POST", f"/assignments/{aid}/pickup", expect=403).json()["error"]["code"] == "WRONG_CODE"
    for _ in range(2):                                                                                                # repeated pickup is harmless
        assert api(u, "POST", f"/assignments/{aid}/pickup", {"confirmation_code": pick["pickup_code"]}, expect=200).json()["status"] == "pickup_confirmed"
    assert (ledger(app)["reserved"], ledger(app)["in_transit"]) == (a0["reserved"] - 5, a0["in_transit"] + 5)
    api(u, "POST", f"/assignments/{aid}/depart", expect=200)
    for _ in range(3):
        assert api(u, "POST", f"/assignments/{aid}/deliver", {"confirmation_code": drop["delivery_code"]}, expect=200).json()["status"] == "delivered"
    assert ledger(app)["delivered"] == a0["delivered"] + 5 and need() == n0 - 5 and all_conserved(app)
    for path in ("cancel", "claim"):
        api(u, "POST", f"/assignments/{aid}/{path}", expect=409)


def test_parallel_claims_have_one_winner(app, load):
    pid, v = load
    crowd = [v] + [vol(app, i) for i in range(1, 8)]
    out = race([lambda x=x: app.assignments.claim(act(app, x), f"{pid}.S0001") for x in crowd])
    assert sum(isinstance(x, dict) for x in out) == 1 and all(x.status == 409 for x in out if not isinstance(x, dict))
    w = app.assignments.get(f"{pid}.S0001")["volunteer_id"]
    assert app.assignments.claim(act(app, w), f"{pid}.S0001")["status"] == "claimed"                                        # repeat


def test_overlap_is_refused_even_in_parallel(app):
    v = vol(app, 3)
    a, b = (mini_plan(app, 1, volunteer="V002") for _ in range(2))
    for p in (a, b):
        app.plans.approve(Ctx(C, "coordinator"), p)
    # Same plan root is needed for a time overlap, so use one plan with two loads at the same time.
    p = mini_plan(app, 2)
    d = app.blobs.get(f"plans/{p}/changes.json")
    for x in d["new"]:
        x["pickup_min"], x["delivery_min"], x["volunteer_id"] = 600, 640, "V002"
    app.blobs.put(f"plans/{p}/changes.json", d)
    app.plans.approve(Ctx(C, "coordinator"), p)
    out = race([lambda i=i: app.assignments.claim(act(app, v), f"{p}.S000{i}") for i in (0, 1)])
    assert sum(isinstance(x, dict) for x in out) == 1 and [x.code for x in out if not isinstance(x, dict)] == ["SCHEDULE_CONFLICT"]


def test_eligibility(api, app, load):
    pid, _ = load
    none = next(x["volunteer_id"] for x in app.state.all("VOLUNTEER") if x["status"] == "available" and x["vehicle_capacity_units"] < 5)
    off = next(x["volunteer_id"] for x in app.state.all("VOLUNTEER") if x["status"] == "inactive")
    for x in (none, off):
        assert api(f"dev-volunteer-{x}", "POST", f"/assignments/{pid}.S0000/claim", expect=403).json()["error"]["code"] == "NOT_ELIGIBLE"
    seen = api(f"dev-volunteer-{none}", "GET", "/assignments/available").json()["items"]
    assert all(a["load_units"] <= 5 or a["recommended_for_you"] for a in seen)
    api(f"dev-volunteer-{off}", "PATCH", "/volunteers/me", {"status": "available"}, expect=403)


def test_ownership(api, app, load):
    pid, v = load
    other, aid = f"dev-volunteer-{vol(app, 2)}", f"{pid}.S0002"
    api(f"dev-volunteer-{v}", "POST", f"/assignments/{aid}/claim", expect=200)
    for p in ("pickup", "depart", "deliver", "cancel"):
        api(other, "POST", f"/assignments/{aid}/{p}", expect=403)
    api("dev-operator-DC02", "POST", f"/assignments/{aid}/pickup", expect=403)
    api("dev-operator-DC01", "POST", f"/assignments/{aid}/pickup", expect=200)
    api("dev-shelter-SH02", "POST", f"/assignments/{aid}/deliver", expect=403)
    api(C, "POST", f"/assignments/{aid}/fail", {"outcome": "lost", "reason": "vehicle accident"}, expect=200)
    assert all_conserved(app)


def test_volunteer_cancel_keeps_stock_reserved(api, app, load):
    pid, v = load
    u, aid, a = f"dev-volunteer-{v}", f"{pid}.S0000", ledger(app)
    api(u, "POST", f"/assignments/{aid}/claim", expect=200)
    r = api(u, "POST", f"/assignments/{aid}/cancel", {"reason": "flat tyre"}, expect=200).json()
    assert r["status"] == "available" and "volunteer_id" not in r and ledger(app)["reserved"] == a["reserved"]
    b = api(C, "POST", f"/assignments/{aid}/cancel", {"reason": "not needed"}, expect=200).json()
    assert b["status"] == "cancelled" and ledger(app)["available"] == a["available"] + 5


def test_returned_goods_go_back_to_stock(api, app, load):
    pid, v = load
    aid, a = f"{pid}.S0001", ledger(app)["available"]
    api(f"dev-volunteer-{v}", "POST", f"/assignments/{aid}/claim", expect=200)
    api(C, "POST", f"/assignments/{aid}/pickup", expect=200)
    api(C, "POST", f"/assignments/{aid}/cancel", expect=409)                                                              # already left the centre
    api(C, "POST", f"/assignments/{aid}/fail", {"outcome": "returned", "reason": "shelter closed"}, expect=200)
    assert ledger(app)["available"] == a + 5


def test_code_lock_after_five_failures(api, app, load):
    pid, v = load
    u, aid = f"dev-volunteer-{v}", f"{pid}.S0002"
    api(u, "POST", f"/assignments/{aid}/claim", expect=200)
    good = app.assignments.get(aid)["pickup_code"]
    bad = "000000" if good != "000000" else "111111"
    for _ in range(5):
        api(u, "POST", f"/assignments/{aid}/pickup", {"confirmation_code": bad}, expect=403)
    assert api(u, "POST", f"/assignments/{aid}/pickup", {"confirmation_code": good}, expect=403).json()["error"]["code"] == "CODE_LOCKED"
    api("dev-operator-DC01", "POST", f"/assignments/{aid}/pickup", expect=200)                                             # staff can still confirm
    api(C, "POST", f"/assignments/{aid}/fail", {"outcome": "returned", "reason": "test"}, expect=200)


def test_direct_run_by_volunteer(api, app):
    v = vol(app, 4)
    u, body = f"dev-volunteer-{v}", {"centre_id": "DC01", "items": {"blankets": 6}, "destination_shelter_id": "SH01"}
    r = api(u, "POST", "/reservations", body, key="direct-run-1", expect=201).json()
    assert api(u, "POST", "/reservations", body, key="direct-run-1", expect=200).json()["assignment_id"] == r["assignment_id"]
    api(u, "POST", "/reservations", {**body, "items": {"blankets": 5000}}, key="direct-run-2", expect=403)
    api(u, "POST", "/reservations", {"centre_id": "DC01", "items": {"blankets": 1}}, key="direct-run-3", expect=422)
    assert r["assignment_id"] in [x["assignment_id"] for x in api(u, "GET", "/volunteers/me/assignments").json()["items"]]
    api(C, "POST", f"/reservations/{r['reservation_id']}/cancel", expect=409)                                              # must go through the delivery
    a = ledger(app)["available"]
    assert api(u, "POST", f"/assignments/{r['assignment_id']}/cancel", expect=200).json()["status"] == "cancelled" and ledger(app)["available"] == a + 6


def test_expired_reservation_blocks_pickup(api, app):
    u = f"dev-volunteer-{vol(app, 5)}"
    r = api(u, "POST", "/reservations", {"centre_id": "DC01", "items": {"blankets": 2}, "destination_shelter_id": "SH01"}, key="expiring-run", expect=201).json()
    Tx(app.store).update(f"RESERVATION#{r['reservation_id']}", set={"expires_at": in_minutes(-1), "g2sk": in_minutes(-1)}).commit()
    a = ledger(app)["available"]
    assert api("dev-operator-DC01", "POST", f"/assignments/{r['assignment_id']}/pickup", expect=409).json()["error"]["code"] == "RESERVATION_EXPIRED"
    assert ledger(app)["available"] == a + 2 and app.assignments.get(r["assignment_id"])["status"] == "cancelled"
