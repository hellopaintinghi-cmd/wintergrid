import json
from pathlib import Path

import pytest
from conftest import C, OP, SH

ROOT = Path(__file__).resolve().parents[1]
SPEC = """GET /auth/me|GET /users/me|GET /zones|GET /zones/{}|GET /vulnerability|GET /vulnerability/{}|GET /vulnerability/map|GET /forecasts|GET /forecasts/{}|GET /forecasts/map|GET /shortages|POST /scenarios
GET /centres|GET /centres/{}/inventory|POST /centres/{}/donations|PATCH /centres/{}/inventory|POST /reservations|POST /reservations/{}/cancel|GET /shelters|GET /shelters/{}|PATCH /shelters/{}|POST /shelters/{}/requests
PATCH /requests/{}|POST /optimization/jobs|GET /optimization/jobs/{}|GET /plans|GET /plans/{}|POST /plans/{}/approve|POST /plans/{}/reject|GET /plans/{}/routes|GET /plans/{}/comparison|GET /volunteers/me/assignments
GET /assignments/available|POST /assignments/{}/claim|POST /assignments/{}/pickup|POST /assignments/{}/deliver|POST /assignments/{}/cancel|POST /reallocation/jobs|GET /reallocation/proposals
POST /reallocation/proposals/{}/approve|GET /notifications|POST /notifications/{}/read|GET /audit|GET /health|GET /ready""".replace("\n", "|").split("|")


def test_every_specified_endpoint_exists(api):
    import re
    have = {f"{m.upper()} {re.sub(r'{[^}]+}', '{}', p.removeprefix('/api/v1'))}" for p, o in api.http.get("/api/v1/openapi.json").json()["paths"].items() for m in o}
    assert not set(SPEC) - have


def test_exported_contract_is_current(api):
    """docs/openapi.json is what the frontend builds against. Regenerate with scripts/export_openapi.py."""
    from export_openapi import contract
    assert json.loads((ROOT / "docs/openapi.json").read_text()) == contract()


def test_health_and_ready_need_no_token(api):
    assert api(None, "GET", "/health", expect=200).json() == {"status": "ok"}
    assert api(None, "GET", "/ready", expect=200).json()["datastore"] is True


def test_error_format(api):
    for r in (api(C, "GET", "/centres/DC99/inventory", expect=404), api(C, "GET", "/nowhere", expect=404), api(C, "POST", "/zones", {}, expect=405), api(None, "GET", "/zones", expect=401),
              api(C, "POST", "/optimization/jobs", {"horizon": 25}, expect=422)):
        e = r.json()["error"]
        assert set(e) == {"code", "message", "details", "correlation_id"} and e["correlation_id"] == r.headers["x-correlation-id"]


def test_unexpected_error_hides_details(api, app, monkeypatch):
    monkeypatch.setattr(app.state, "all", lambda t: 1 / 0)
    r = api(C, "GET", "/centres", expect=500)
    assert r.json()["error"]["code"] == "INTERNAL_ERROR" and "division" not in r.text and "Traceback" not in r.text


def test_datastore_outage_is_503(api, app, monkeypatch):
    from botocore.exceptions import EndpointConnectionError
    tok = api.token(C)

    def down(*a, **k):
        raise EndpointConnectionError(endpoint_url="http://internal-host")
    monkeypatch.setattr(app.store, "get", down)
    r = api(None, "GET", "/auth/me", token=tok, expect=503)
    assert r.json()["error"]["code"] == "DEPENDENCY_UNAVAILABLE" and "internal-host" not in r.text


def test_body_limit_and_unknown_fields(api):
    assert api(OP, "POST", "/centres/DC01/donations", {"items": {"blankets": 1}, "note": "x" * 300_000}).status_code == 413
    api(OP, "POST", "/centres/DC01/donations", {"items": {"blankets": 1}, "available": 999}, expect=422)


def test_security_headers_and_cors(api):
    r = api.http.options("/api/v1/zones", headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET"})
    assert r.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert "access-control-allow-origin" not in api.http.get("/api/v1/health", headers={"Origin": "https://evil.example"}).headers
    assert r.headers["x-content-type-options"] == "nosniff"


def test_rate_limit():
    from backend.app.middleware.http import Guard
    g = Guard(None, 1, 5)
    assert [g._limited("a") for _ in range(7)] == [False] * 5 + [True] * 2 and not g._limited("b")


def test_pagination_walks_everything_once(api):
    seen, cur = [], None
    while True:
        p = api(C, "GET", "/requests?zone_id=Z16&limit=2" + (f"&cursor={cur}" if cur else ""), expect=200).json()
        seen += [x["request_id"] for x in p["items"]]
        cur = p["next_cursor"]
        if not cur:
            break
    assert len(seen) == len(set(seen)) > 2
    assert api(C, "GET", "/requests?zone_id=Z16&cursor=garbage", expect=400).json()["error"]["code"] == "INVALID_CURSOR"


def test_shelter_update_and_version(api):
    v = api(SH, "GET", "/shelters/SH01").json()
    r = api(SH, "PATCH", "/shelters/SH01", {"current_occupancy": 31, "expected_version": v["version"]}, expect=200).json()
    assert r["free_beds"] == v["capacity_beds"] - 31
    api(SH, "PATCH", "/shelters/SH01", {"current_occupancy": 32, "expected_version": v["version"]}, expect=409)
    api(SH, "PATCH", "/shelters/SH01", {"current_occupancy": 4000, "expected_version": r["version"]}, expect=422)


def test_request_lifecycle(api):
    q = api(SH, "POST", "/shelters/SH01/requests", {"resource": "blankets", "quantity": 40, "priority": "high", "deadline": "2026-12-31T18:00:00+05:30"}, key="request-001", expect=201).json()
    assert q["deadline"] == "2026-12-31T12:30:00.000Z"
    u = f"/requests/{q['request_id']}"
    q = api(SH, "PATCH", u, {"expected_version": 1, "received_elsewhere": 15}, expect=200).json()
    assert (q["outstanding_quantity"], q["status"]) == (25, "partially_fulfilled")
    api(SH, "PATCH", u, {"expected_version": 1, "received_elsewhere": 15}, expect=409)                      # a repeat does not count twice
    assert api(SH, "PATCH", u, {"expected_version": 2, "cancel": True}, expect=200).json()["status"] == "cancelled"
    api(SH, "PATCH", u, {"expected_version": 3, "requested_quantity": 5}, expect=409)


# ------------------------------------------------------------------ intelligence
def test_vulnerability_and_maps(api):
    v = api(C, "GET", "/vulnerability", expect=200).json()
    z = api(C, "GET", "/vulnerability/Z13", expect=200).json()
    assert len(v["zones"]) == 30 and v["meta"]["data_status"] == "simulation_based" and "Z13" in json.dumps(z)
    g = api(C, "GET", "/vulnerability/map", expect=200).json()["geojson"]
    assert len(g["features"]) == 30 and {f["geometry"]["type"] for f in g["features"]} == {"Polygon"}
    api(C, "GET", "/vulnerability/Z99", expect=404)
    api(C, "GET", "/vulnerability?date=not-a-date", expect=422)


def test_forecasts(api):
    f = api(C, "GET", "/forecasts?horizon=48&resource=blankets", expect=200).json()
    assert f["count"] == 30 and all(x["lower"] <= x["point"] <= x["upper"] for x in f["forecasts"]) and "SYNTHETIC" in f["meta"]["disclaimer"]
    assert len(api(C, "GET", "/forecasts/Z02?explain=blankets", expect=200).json()["forecasts"]) == 12
    assert len(api(C, "GET", "/forecasts/map?horizon=72", expect=200).json()["geojson"]["features"]) == 30


def test_shortages_use_current_stock(api, app):
    a = api(C, "GET", "/shortages?horizon=24", expect=200).json()["shortages"]
    before = sum(x["accessible_supply"] for x in a if x["resource"] == "warm_clothing")
    for c in app.state.all("CENTRE"):
        n = app.store.get(f"CENTRE#{c['centre_id']}", "INV#warm_clothing")["available"]
        api(C, "PATCH", f"/centres/{c['centre_id']}/inventory", {"resource": "warm_clothing", "action": "damage", "quantity": n, "reason": "flood test"}, expect=200)
    after = [x for x in api(C, "GET", "/shortages?horizon=24").json()["shortages"] if x["resource"] == "warm_clothing"]
    assert before > 0 and sum(x["accessible_supply"] for x in after) == 0
    for c in app.state.all("CENTRE"):
        n = app.store.get(f"CENTRE#{c['centre_id']}", "INV#warm_clothing")["unavailable"]
        api(C, "PATCH", f"/centres/{c['centre_id']}/inventory", {"resource": "warm_clothing", "action": "restore", "quantity": n, "reason": "flood test"}, expect=200)


def test_scenario_changes_nothing(api, app):
    inv = [app.state.inventory(["DC01"]), app.state.requests("SH01")]
    r = api(C, "POST", "/scenarios", {"scenario": {"temperature_delta_c": -5, "duration_days": 3}}, expect=200).json()
    d = r["forecast"]["summary"]["city_demand"]["blankets|72h"]
    assert r["hypothetical"] and d["scenario"] > d["baseline"] and [app.state.inventory(["DC01"]), app.state.requests("SH01")] == inv
    api(C, "POST", "/scenarios", {"scenario": {"temperature_delta_c": -99}}, expect=422)


def test_forecast_update_computes_the_factor_itself(api, app):
    r = api(C, "POST", "/forecasts/updates", {"source": "scenario", "scenario": {"temperature_delta_c": -4}}, expect=202).json()
    assert r["demand_factor"] > 1.1 and r["replanning"] and app.store.get(f"OUTBOX#{r['event_id']}")["event"]["event_type"] == "ColdWaveForecastUpdated"
    api(C, "POST", "/forecasts/updates", {"source": "scenario", "scenario": {}, "demand_factor": 5}, expect=422)


def test_overview_is_small_and_complete(api):
    r = api(C, "GET", "/overview", expect=200)
    o = r.json()
    assert len(o["zones"]) == 30 and len(o["centres"]) == 12 and len(o["shelters"]) == 20 and len(r.content) < 100_000


@pytest.mark.parametrize("path", ["/plans/nope", "/optimization/jobs/nope", "/assignments/x.y/claim", "/reallocation/proposals/nope", "/notifications/nope/read"])
def test_unknown_ids(api, path):
    u, m = ("dev-volunteer-V002" if "claim" in path else C), ("POST" if path.endswith(("claim", "read")) else "GET")
    api(u, m, path, expect=404)


# ------------------------------------------------------------------ additions for the frontend (Part 6)
def test_every_strategy_in_the_contract_exists_in_the_engine(api, app):
    s = api.http.get("/api/v1/openapi.json").json()["components"]["schemas"]["OptimizationIn"]["properties"]["strategy"]["enum"]
    assert set(s) == set(app.intelligence.opt.cfg["strategies"])


def test_history_never_passes_the_forecast_date(api):
    h = api(SH, "GET", "/forecasts/history?resource=blankets&days=30", expect=200).json()
    z = api(SH, "GET", "/forecasts/history?resource=blankets&days=30&zone_id=Z13", expect=200).json()
    assert len(h["days"]) == 30 and h["days"][-1]["date"] == h["issuance_date"] and h["demand_data_type"] == "synthetic"
    assert sum(d["demand"] for d in z["days"]) < sum(d["demand"] for d in h["days"])
    api(SH, "GET", "/forecasts/history?resource=gold", expect=422)
    api(SH, "GET", "/forecasts/history?resource=blankets&zone_id=Z99", expect=404)


def test_zone_population_and_community_points(api):
    assert api(C, "GET", "/zones/Z13", expect=200).json()["demographics"]["population"] > 0
    p = api("dev-volunteer-V002", "GET", "/community-points", expect=200).json()["items"]
    assert len(p) == 30 and p[0]["destination_id"] == "CDP-Z01"


def test_volunteer_list_is_for_coordinators_and_minimal(api):
    v = api(C, "GET", "/volunteers", expect=200).json()["items"]
    assert len(v) == 150 and not {"latitude", "longitude", "active"} & set(v[0])
    api(OP, "GET", "/volunteers", expect=403)


def test_centre_history_is_limited_to_the_own_centre(api):
    api(OP, "PATCH", "/centres/DC01/inventory", {"resource": "blankets", "action": "count_up", "quantity": 1, "reason": "recount"}, expect=200)
    assert api(OP, "GET", "/centres/DC01/history", expect=200).json()["items"][0]["action"] == "inventory_count_up"
    api(OP, "GET", "/centres/DC02/history", expect=403)


def test_sandbox_is_isolated_from_operations(api):
    before = api(C, "GET", "/overview").json()
    lab = api(C, "POST", "/demo/sandbox", {"blankets": 100}, expect=201).json()["centre_id"]
    a = api(C, "POST", "/reservations", {"centre_id": lab, "items": {"blankets": 70}}, key="sandbox-a-70", expect=201).json()
    e = api(C, "POST", "/reservations", {"centre_id": lab, "items": {"blankets": 50}}, key="sandbox-b-50", expect=409).json()
    assert e["error"]["code"] == "INSUFFICIENT_STOCK"
    assert api(C, "GET", f"/centres/{lab}/inventory").json()["items"][0]["available"] == 30
    assert [x["action"] for x in api(C, "GET", f"/audit?entity=centre&entity_id={lab}").json()["items"]] == ["reservation_rejected", "sandbox_created"]
    assert lab not in [c["centre_id"] for c in api(C, "GET", "/centres").json()["items"]] and api(C, "GET", "/overview").json() == before
    api(C, "POST", f"/reservations/{a['reservation_id']}/cancel", expect=200)
    api(OP, "POST", "/demo/sandbox", {}, expect=403)


def test_scenario_stock_changes_affect_shortage_and_planning_only(api, app):
    body = lambda **k: {"scenario": {"temperature_delta_c": -4, "duration_days": 3, **k}}  # noqa: E731
    unmet = lambda **k: api(C, "POST", "/scenarios", body(**k), expect=200).json()["forecast"]["summary"]["unmet_central_72h_scenario"]  # noqa: E731
    assert unmet(inventory_factor=0.5) > unmet() > unmet(additional_inventory={"blankets": 20000})
    st = app.state.load()
    w = app.intelligence.what_if(st, {"id": "x", "inventory_factor": 0.5, "shelter_capacity_factor": 2})
    total = lambda s: sum(b["blankets"]["available"] for b in s["inventory"].values())  # noqa: E731
    assert abs(total(w) - total(st) / 2) <= 12 and w["shelters"][0]["capacity_beds"] == 2 * st["shelters"][0]["capacity_beds"]
    assert total(app.state.load()) == total(st)


def test_coordinators_can_list_jobs_of_everyone(api):
    j = api("dev-coordinator-2", "POST", "/optimization/jobs", {"horizon": 24}, expect=202).json()["job_id"]
    api("dev-coordinator-2", "POST", f"/optimization/jobs/{j}/cancel", expect=200)
    ids = lambda q: [x["job_id"] for x in api(C, "GET", f"/optimization/jobs{q}", expect=200).json()["items"]]  # noqa: E731
    assert j in ids("?scope=all") and j not in ids("")
    api(SH, "GET", "/optimization/jobs?scope=all", expect=403)
