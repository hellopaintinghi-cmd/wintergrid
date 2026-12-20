"""Vulnerability, forecasts, shortages, scenarios and the map view. Read-only decision support."""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Query

from ..dependencies import A, Coordinator, User
from ..errors import Unprocessable
from ..repositories.store import Tx
from ..schemas.models import Date, ForecastUpdateIn, GeoOut, Horizon, Page, ScenarioRequest
from ..services.core import audit, emit
from ..services.intelligence import PLAN_RESOURCES

r = APIRouter(tags=["intelligence"])
Resource = Literal["blankets", "food_packages", "warm_clothing", "shelter_beds"]
NOTE = "Synthetic demonstration data. Scores and forecasts support planning; they never decide who receives help."


@r.get("/zones", response_model=Page[dict])
def zones(app: A, ctx: User):
    v = app.intelligence.vulnerability()["zones"]
    z = [{k: x[k] for k in ("zone_id", "zone_name", "vulnerability_score", "risk_category", "data_status")} for x in v]
    return {"items": z, "count": len(z)}


@r.get("/zones/{zone_id}")
def zone(zone_id: str, app: A, ctx: User) -> dict:
    ai = app.intelligence
    v = ai.vulnerability_zone(zone_id)
    return {"zone_id": zone_id, "zone_name": ai.fe.zone_names[zone_id], "demographics": ai.population(zone_id), "vulnerability": v, "forecasts": [f for f in ai.forecasts()["forecasts"] if f["zone_id"] == zone_id],
            "shelters": [s["shelter_id"] for s in app.state.all("SHELTER") if s["zone_id"] == zone_id], "centres": [c["centre_id"] for c in app.state.all("CENTRE") if c["zone_id"] == zone_id], "note": NOTE}


@r.get("/vulnerability")
def vulnerability(app: A, ctx: User, date: str = Query("normal_winter", max_length=30)) -> dict:
    return app.intelligence.vulnerability(date)


@r.get("/vulnerability/map", response_model=GeoOut)
def vulnerability_map(app: A, ctx: User, date: str = Query("normal_winter", max_length=30)):
    return {"layer": "vulnerability", "geojson": app.intelligence.vulnerability_map(date)}


@r.get("/vulnerability/{zone_id}")
def vulnerability_zone(zone_id: str, app: A, ctx: User, date: str = Query("normal_winter", max_length=30)) -> dict:
    return app.intelligence.vulnerability_zone(zone_id, date)


@r.get("/forecasts")
def forecasts(app: A, ctx: User, weather: Literal["demo", "live"] = "demo", issuance_date: Optional[Date] = None, horizon: Optional[Horizon] = None, resource: Optional[Resource] = None) -> dict:
    """`weather=live` uses the real Open-Meteo forecast; demand history stays synthetic. If it cannot be reached the response says so."""
    f = app.intelligence.forecasts(issuance_date, weather == "live")
    rows = [x for x in f["forecasts"] if (horizon is None or x["horizon_hours"] == horizon) and (resource is None or x["resource"] == resource)]
    return {"meta": f["meta"], "forecasts": rows, "count": len(rows)}


@r.get("/forecasts/map", response_model=GeoOut)
def forecast_map(app: A, ctx: User, horizon: Horizon = 24, issuance_date: Optional[Date] = None):
    return {"layer": "forecast", "geojson": app.intelligence.forecast_map(horizon, issuance_date)}


@r.get("/forecasts/history")
def forecast_history(app: A, ctx: User, resource: Resource, zone_id: Optional[str] = Query(None, max_length=10), days: int = Query(30, ge=7, le=72)) -> dict:
    """Daily synthetic demand and real minimum temperature before the demo forecast date, for one zone or the city."""
    return app.intelligence.history(resource, zone_id, days)


@r.get("/community-points", response_model=Page[dict])
def community_points(app: A, ctx: User):
    """Hypothetical distribution points: the road node nearest each zone's centre."""
    p = app.intelligence.community_points()
    return {"items": p, "count": len(p)}


@r.get("/forecasts/{zone_id}")
def forecast_zone(zone_id: str, app: A, ctx: User, issuance_date: Optional[Date] = None, explain: Optional[Resource] = None, horizon: Horizon = 48) -> dict:
    app.intelligence.zone(zone_id)
    f = app.intelligence.forecasts(issuance_date)
    out = {"meta": f["meta"], "forecasts": [x for x in f["forecasts"] if x["zone_id"] == zone_id]}
    if explain:
        out["explanation"] = app.intelligence.explain_forecast(zone_id, horizon, explain, issuance_date)
    return out


@r.post("/forecasts/updates", status_code=202)
def forecast_update(body: ForecastUpdateIn, app: A, ctx: Coordinator) -> dict:
    """Recompute the forecast (live weather or hypothetical scenario) and start reallocation proposals if demand moved by 10% or more.

    The change is computed on the server; a factor sent by a client is never accepted here."""
    ai = app.intelligence
    base, _ = ai.frame()
    new, meta = ai.frame(None, body.scenario.engine() if body.scenario else None, body.source == "live")
    tot = [float(f[f["resource"].isin(PLAN_RESOURCES)]["point"].sum()) for f in (base, new)]
    k = round(tot[1] / tot[0], 3) if tot[0] else 1.0
    if not 0 < k <= 5:
        raise Unprocessable("the forecast change is outside the supported range")
    out = {"source": body.source, "hypothetical": body.source == "scenario", "demand_factor": k, "weather": meta, "replanning": abs(k - 1) >= 0.1, "note": NOTE}
    if out["replanning"]:
        tx = Tx(app.store)
        audit(tx, ctx, "forecast", "city", "updated", {"source": body.source, "demand_factor": k})
        out["event_id"] = emit(tx, ctx, "ColdWaveForecastUpdated", {"scope": "city"}, {"demand_factor": k, "source": body.source, "hypothetical": out["hypothetical"]})
        tx.commit()
    return out


@r.get("/shortages")
def shortages(app: A, ctx: Coordinator, horizon: Horizon = 72, issuance_date: Optional[Date] = None) -> dict:
    """Predicted demand against stock and beds available right now."""
    ai = app.intelligence
    return ai.shortages(app.state.load(), horizon, issuance_date, ai.frame(issuance_date)[0])


@r.post("/scenarios")
def scenario(body: ScenarioRequest, app: A, ctx: Coordinator) -> dict:
    """Hypothetical what-if. Changes nothing and reserves nothing."""
    sc = body.scenario.engine()
    ai = app.intelligence
    return {**ai.simulate(sc, body.issuance_date, app.state.load()), "map": ai.forecast_map(72, body.issuance_date, sc), "hypothetical": True, "note": NOTE}


@r.get("/overview")
def overview(app: A, ctx: Coordinator, horizon: Horizon = 72) -> dict:
    """Everything the live map needs at start-up in one small payload. Routes are loaded per plan."""
    ai, st = app.intelligence, app.state.load()
    vul = {z["zone_id"]: z for z in ai.vulnerability()["zones"]}
    short = ai.shortages(st, horizon, None, ai.frame()[0])
    zs: dict = {z: {"zone_id": z, "zone_name": v["zone_name"], "vulnerability_score": v["vulnerability_score"], "risk_category": v["risk_category"], "resources": {}} for z, v in vul.items()}
    for s in short["shortages"]:
        zs[s["zone_id"]]["resources"][s["resource"]] = {k: s[k] for k in ("demand_central", "demand_upper", "accessible_supply", "unmet_demand", "coverage_pct", "shortage_category")}
    plans = []
    for root in app.state.active_roots():
        n: dict = {}
        for a in app.state.assignments(root["root_id"]):
            n[a["status"]] = n.get(a["status"], 0) + 1
        plans.append({"root_id": root["root_id"], "plan_id": root["plan_id"], "status": root["status"], "assignments_by_status": n, "total_assignments": sum(n.values())})
    return {"zones": list(zs.values()), "shortage_summary": short["summary"],
            "centres": [{k: c[k] for k in ("centre_id", "centre_name", "zone_id", "latitude", "longitude")} |
                        {"inventory": {r_: {b: i[b] for b in ("available", "reserved", "in_transit", "delivered", "incoming")} for r_, i in st["inventory"][c["centre_id"]].items()}} for c in st["centres"]],
            "shelters": [{k: s[k] for k in ("shelter_id", "shelter_name", "zone_id", "latitude", "longitude", "capacity_beds", "current_occupancy", "operating_status")} |
                         {"free_beds": s["capacity_beds"] - s["current_occupancy"], "outstanding": {x: st["outstanding"].get((s["shelter_id"], x), 0) for x in PLAN_RESOURCES}} for s in st["shelters"]],
            "active_plans": plans, "horizon_hours": horizon, "note": NOTE}
