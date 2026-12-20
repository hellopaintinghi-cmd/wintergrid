"""Accounts, donation centres, reservations, shelters, deliveries, notifications and audit."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Query, Response

from ..dependencies import A, Coordinator, Cursor, Key, Limit, OptKey, User
from ..errors import Forbidden, Unprocessable
from ..repositories.store import Tx
from ..schemas import models as M
from ..services.core import COORDINATOR, OPERATOR, SHELTER, VOLUNTEER, audit, clean, iso, new_id, now
from ..services.inventory import new_item

r = APIRouter()


def page(items: list, cursor: str | None = None) -> dict:
    return {"items": items, "count": len(items), "next_cursor": cursor}


def _utc(d: datetime | None) -> str | None:
    return iso(d if d.tzinfo else d.replace(tzinfo=timezone.utc)) if d else None


# ------------------------------------------------------------------------------------------------ account
@r.get("/auth/me", response_model=M.UserOut, tags=["account"])
def auth_me(ctx: User):
    """Identity and role behind the current token."""
    return {"sub": ctx.sub, "role": ctx.role, "org_id": ctx.org_id, "display_name": ctx.name, "centre_id": ctx.centre_id, "shelter_id": ctx.shelter_id, "volunteer_id": ctx.volunteer_id}


@r.get("/users/me", response_model=M.UserOut, tags=["account"])
def users_me(app: A, ctx: User):
    """Full profile, including the linked volunteer record."""
    u = clean(app.store.get(f"USER#{ctx.sub}", "PROFILE"))
    if ctx.volunteer_id:
        u["volunteer"] = clean(app.state.one("VOLUNTEER", ctx.volunteer_id), "claim_seq")
    return u


# ------------------------------------------------------------------------------------------------ centres
@r.get("/centres", response_model=M.Page[M.CentreOut], tags=["centres"])
def centres(app: A, ctx: User):
    return page(app.state.all("CENTRE"))


@r.get("/centres/{centre_id}/inventory", response_model=M.Page[M.InventoryOut], response_model_exclude_unset=True, tags=["centres"])
def inventory(centre_id: str, app: A, ctx: User):
    """Coordinators and the centre's own operators see the full ledger; everyone else sees free stock only."""
    rows = app.inventory.list(centre_id)
    if not (ctx.role == COORDINATOR or (ctx.role == OPERATOR and ctx.centre_id == centre_id)):
        rows = [{k: i[k] for k in ("centre_id", "resource", "available", "updated_at")} for i in rows]
    return page(rows)


@r.post("/centres/{centre_id}/donations", status_code=201, tags=["centres"])
def donate(centre_id: str, body: M.DonationIn, app: A, ctx: User, key: OptKey = None) -> dict:
    out, rep = app.inventory.donate(ctx, centre_id, body.items, body.status, body.note, key)
    return out | {"replayed": rep}


@r.patch("/centres/{centre_id}/inventory", tags=["centres"])
def adjust(centre_id: str, body: M.InventoryPatch, app: A, ctx: User, key: OptKey = None) -> dict:
    out, rep = app.inventory.adjust(ctx, centre_id, body.resource, body.action, body.quantity, body.expected_version, body.reason, key)
    return out | {"replayed": rep, "inventory": [i for i in app.inventory.list(centre_id) if i["resource"] == body.resource][0]}


@r.get("/centres/{centre_id}/reservations", response_model=M.Page[M.ReservationOut], tags=["centres"])
def centre_reservations(centre_id: str, app: A, ctx: User, status: Literal["active", "picked_up", "consumed", "cancelled", "expired", "released"] = "active", limit: Limit = 50, cursor: Cursor = None):
    ctx.centre(centre_id)
    items, cur = app.store.query(f"CENTRE#{centre_id}#RES", status + "#", index="g1", limit=limit, cursor=cursor)
    return page([clean(i) for i in items], cur)


@r.get("/centres/{centre_id}/assignments", response_model=M.Page[M.AssignmentOut], response_model_exclude_unset=True, tags=["centres"])
def centre_assignments(centre_id: str, app: A, ctx: User):
    """Current deliveries leaving this centre, with pickup codes."""
    ctx.centre(centre_id)
    return page([app.assignments.view(ctx, a) for a in app.state.current() if a["centre_id"] == centre_id])


@r.get("/centres/{centre_id}/history", response_model=M.Page[M.AuditOut], tags=["centres"])
def centre_history(centre_id: str, app: A, ctx: User, limit: Limit = 20, cursor: Cursor = None):
    """Recent stock changes of this centre (its own audit trail). Newest first."""
    ctx.centre(centre_id)
    items, cur = app.store.query(f"AUDIT#centre#{centre_id}", limit=limit, cursor=cursor, forward=False)
    return page([clean(i) for i in items], cur)


@r.post("/demo/sandbox", status_code=201, tags=["demonstration"])
def sandbox(body: M.SandboxIn, app: A, ctx: Coordinator) -> dict:
    """Creates an isolated ledger for the concurrency demonstration. It uses the real reservation endpoints, but it is not
    listed as a centre, so no map, forecast, plan or total ever sees it."""
    cid = new_id("LAB")[:16]
    tx = Tx(app.store)
    ttl = {"ttl": int(now().timestamp()) + 86400}
    tx.put({"pk": f"CENTRE#{cid}", "sk": "META", "centre_id": cid, "demonstration": True, **ttl})
    tx.put(new_item(cid, "blankets", body.blankets) | ttl)
    audit(tx, ctx, "centre", cid, "sandbox_created", {"blankets": body.blankets})
    tx.commit()
    return {"centre_id": cid, "resource": "blankets", "available": body.blankets, "demonstration": True}


@r.post("/reservations", response_model=M.ReservationOut, status_code=201, tags=["reservations"], responses={409: {"model": M.ErrorOut, "description": "Not enough stock"}})
def reserve(body: M.ReservationIn, app: A, ctx: User, key: Key, response: Response):
    """Atomic: either all items are reserved or none. A repeated Idempotency-Key returns the first result (200)."""
    if ctx.role == VOLUNTEER:
        if not body.destination_shelter_id:
            raise Unprocessable("volunteers must name the destination shelter")
        app.inventory.check(body.items)
        out, rep = app.assignments.direct(ctx, body.centre_id, body.destination_shelter_id, body.items, key, body.ttl_minutes)
    else:
        if body.destination_shelter_id:
            raise Unprocessable("only volunteers create direct deliveries; use a plan instead")
        out, rep = app.reservations.create(ctx, body.centre_id, body.items, key, body.ttl_minutes, body.note)
    if rep:
        response.status_code = 200
    return out | {"replayed": rep}


@r.post("/reservations/{reservation_id}/cancel", response_model=M.ReservationOut, tags=["reservations"])
def cancel_reservation(reservation_id: str, app: A, ctx: User):
    return app.reservations.cancel(ctx, reservation_id)


# ------------------------------------------------------------------------------------------------ shelters
@r.get("/shelters", response_model=M.Page[M.ShelterOut], response_model_exclude_unset=True, tags=["shelters"])
def shelters(app: A, ctx: User, zone_id: Optional[str] = Query(None, max_length=10)):
    return page([s | {"free_beds": s["capacity_beds"] - s["current_occupancy"]} for s in app.state.all("SHELTER") if zone_id in (None, s["zone_id"])])


@r.get("/shelters/{shelter_id}", response_model=M.ShelterOut, response_model_exclude_unset=True, tags=["shelters"])
def shelter(shelter_id: str, app: A, ctx: User):
    d = app.shelters.detail(shelter_id)
    if not (ctx.role == COORDINATOR or (ctx.role == SHELTER and ctx.shelter_id == shelter_id)):
        d.pop("requests")
    return d


@r.patch("/shelters/{shelter_id}", response_model=M.ShelterOut, response_model_exclude_unset=True, tags=["shelters"])
def patch_shelter(shelter_id: str, body: M.ShelterPatch, app: A, ctx: User):
    ch = body.model_dump(exclude_none=True, exclude={"expected_version"})
    if not ch:
        raise Unprocessable("nothing to change")
    return app.shelters.update(ctx, shelter_id, ch, body.expected_version)


@r.post("/shelters/{shelter_id}/requests", response_model=M.RequestOut, status_code=201, tags=["shelters"])
def new_request(shelter_id: str, body: M.RequestIn, app: A, ctx: User, key: OptKey = None):
    return app.shelters.request(ctx, shelter_id, body.resource, body.quantity, body.priority, _utc(body.deadline), key)[0]


@r.patch("/requests/{request_id}", response_model=M.RequestOut, tags=["shelters"])
def patch_request(request_id: str, body: M.RequestPatch, app: A, ctx: User):
    """A material change starts a reallocation proposal for the affected plan. Nothing is redirected without approval."""
    d = body.model_dump(exclude_none=True, exclude={"expected_version", "cancel", "deadline"})
    if not d and not body.cancel and not body.deadline:
        raise Unprocessable("nothing to change")
    return app.shelters.change(ctx, request_id, body.expected_version, d.get("requested_quantity"), d.get("received_elsewhere"), body.cancel, d.get("priority"), _utc(body.deadline))


@r.get("/requests", response_model=M.Page[M.RequestOut], tags=["shelters"])
def zone_requests(app: A, ctx: Coordinator, zone_id: str = Query(max_length=10), status: Literal["open", "partially_fulfilled", "fulfilled", "cancelled"] = "open", limit: Limit = 50, cursor: Cursor = None):
    items, cur = app.store.query(f"REQ#ZONE#{zone_id}", status + "#", index="g2", limit=limit, cursor=cursor)
    return page([clean(i) for i in items], cur)


@r.get("/shelters/{shelter_id}/deliveries", response_model=M.Page[M.AssignmentOut], response_model_exclude_unset=True, tags=["shelters"])
def shelter_deliveries(shelter_id: str, app: A, ctx: User):
    """Current deliveries to this shelter, with delivery codes."""
    ctx.shelter(shelter_id)
    return page([app.assignments.view(ctx, a) for a in app.state.current() if a["destination_id"] == shelter_id])


# ------------------------------------------------------------------------------------------------ deliveries
@r.get("/volunteers", response_model=M.Page[M.VolunteerOut], tags=["deliveries"])
def volunteers(app: A, ctx: Coordinator):
    """Demo volunteers without names or exact home locations."""
    keep = ("volunteer_id", "home_zone_id", "status", "availability", "available_hours_per_week", "vehicle_type", "vehicle_capacity_units")
    n: dict = {}
    for a in app.state.current():
        if a["status"] in ("claimed", "pickup_confirmed", "in_transit"):
            n[a["volunteer_id"]] = n.get(a["volunteer_id"], 0) + 1
    return page([{k: v[k] for k in keep} | {"active_loads": n.get(v["volunteer_id"], 0)} for v in app.state.all("VOLUNTEER")])


@r.get("/volunteers/me/assignments", response_model=M.Page[M.AssignmentOut], response_model_exclude_unset=True, tags=["deliveries"])
def my_assignments(app: A, ctx: User, status: Optional[Literal["claimed", "pickup_confirmed", "in_transit", "delivered", "cancelled", "failed"]] = None, limit: Limit = 50, cursor: Cursor = None):
    ctx.need(VOLUNTEER)
    items, cur = app.store.query(f"VOLUNTEER#{ctx.volunteer_id}#ASSIGN", status + "#" if status else "", index="g1", limit=limit, cursor=cursor)
    return page([app.assignments.view(ctx, a) for a in items], cur)


@r.get("/volunteers/me/routes", response_model=M.GeoOut, tags=["deliveries"])
def my_routes(app: A, ctx: User):
    """Planned road geometry for the volunteer's own current loads."""
    ctx.need(VOLUNTEER)
    feats = []
    for root in app.state.active_roots():
        mine = {a["shipment_id"] for a in app.state.assignments(root["root_id"]) if a.get("volunteer_id") == ctx.volunteer_id and a["status"] in ("claimed", "pickup_confirmed", "in_transit")}
        if mine:
            g = app.blobs.get(app.plans.get(root["plan_id"])["blob_prefix"] + "route_network.json")
            feats += [f for f in g["features"] if f["properties"]["volunteer_id"] == ctx.volunteer_id and mine & set(f["properties"]["shipments"])]
    return {"layer": "my_routes", "geojson": {"type": "FeatureCollection", "features": feats}}


@r.patch("/volunteers/me", tags=["deliveries"])
def my_status(body: M.VolunteerPatch, app: A, ctx: User) -> dict:
    ctx.need(VOLUNTEER)
    tx = Tx(app.store)
    tx.update(f"VOLUNTEER#{ctx.volunteer_id}", set={"status": body.status, "updated_at": iso()}, add={"claim_seq": 1}, cond="#status <> :i", vals={":i": "inactive"}, err=Forbidden("an inactive volunteer must be reactivated by the NGO"))
    audit(tx, ctx, "volunteer", ctx.volunteer_id, f"marked_{body.status}")
    tx.commit()
    return clean(app.state.one("VOLUNTEER", ctx.volunteer_id), "claim_seq")


@r.get("/assignments/available", response_model=M.Page[M.AssignmentOut], response_model_exclude_unset=True, tags=["deliveries"])
def available(app: A, ctx: User, centre_id: Optional[str] = Query(None, max_length=20), limit: Limit = 50, cursor: Cursor = None):
    """Volunteers see only loads they may carry: suggested to them, or within their own vehicle capacity. A page can hold fewer than `limit`."""
    ctx.need(VOLUNTEER, COORDINATOR)
    items, cur = app.store.query("ASSIGN#available", index="g2", limit=limit, cursor=cursor)
    if ctx.role == VOLUNTEER:
        v = app.state.one("VOLUNTEER", ctx.volunteer_id)
        items = [a for a in items if v["status"] == "available" and (a["planned_volunteer_id"] == ctx.volunteer_id or a["load_units"] <= v["vehicle_capacity_units"])]
        items.sort(key=lambda a: a["planned_volunteer_id"] != ctx.volunteer_id)
    return page([app.assignments.view(ctx, a) for a in items if centre_id in (None, a["centre_id"])], cur)


@r.get("/assignments", response_model=M.Page[M.AssignmentOut], response_model_exclude_unset=True, tags=["deliveries"])
def by_status(app: A, ctx: Coordinator, status: Literal["proposed", "available", "claimed", "pickup_confirmed", "in_transit", "delivered", "cancelled", "failed"], limit: Limit = 50, cursor: Cursor = None):
    items, cur = app.store.query(f"ASSIGN#{status}", index="g2", limit=limit, cursor=cursor)
    return page([app.assignments.view(ctx, a) for a in items], cur)


X = dict(response_model=M.AssignmentOut, response_model_exclude_unset=True, tags=["deliveries"], responses={409: {"model": M.ErrorOut, "description": "The delivery is not in the right state"}})


@r.post("/assignments/{assignment_id}/claim", **X)
def claim(assignment_id: str, app: A, ctx: User):
    """Exactly one volunteer can win. Repeating a successful claim is harmless."""
    return app.assignments.claim(ctx, assignment_id)


@r.post("/assignments/{assignment_id}/pickup", **X)
def pickup(assignment_id: str, app: A, ctx: User, body: M.CodeIn = M.CodeIn()):
    return app.assignments.pickup(ctx, assignment_id, body.confirmation_code)


@r.post("/assignments/{assignment_id}/depart", **X)
def depart(assignment_id: str, app: A, ctx: User):
    return app.assignments.depart(ctx, assignment_id)


@r.post("/assignments/{assignment_id}/deliver", **X)
def deliver(assignment_id: str, app: A, ctx: User, body: M.CodeIn = M.CodeIn()):
    return app.assignments.deliver(ctx, assignment_id, body.confirmation_code)


@r.post("/assignments/{assignment_id}/cancel", **X)
def cancel(assignment_id: str, app: A, ctx: User, body: M.CancelIn = M.CancelIn()):
    return app.assignments.cancel(ctx, assignment_id, body.scope, body.reason)


@r.post("/assignments/{assignment_id}/fail", **X)
def fail(assignment_id: str, body: M.FailIn, app: A, ctx: Coordinator):
    """Goods left the centre but did not arrive: returned to stock or lost."""
    return app.assignments.fail(ctx, assignment_id, body.outcome, body.reason)


# ------------------------------------------------------------------------------------------------ notifications and audit
@r.get("/notifications", response_model=M.Page[M.NotificationOut], tags=["notifications"])
def notifications(app: A, ctx: User, limit: Limit = 50, cursor: Cursor = None):
    """Newest first. Poll every 10 to 30 seconds."""
    return page(*app.notifications.list(ctx.sub, limit, cursor))


@r.post("/notifications/{notification_id}/read", response_model=M.NotificationOut, tags=["notifications"])
def read_notification(notification_id: str, app: A, ctx: User):
    return app.notifications.read(ctx.sub, notification_id)


@r.get("/audit", response_model=M.Page[M.AuditOut], tags=["audit"])
def audit_log(app: A, ctx: Coordinator, entity: Optional[Literal["centre", "shelter", "volunteer", "reservation", "assignment", "plan", "job", "forecast"]] = None, entity_id: Optional[str] = Query(None, max_length=120),
              day: Optional[M.Date] = None, limit: Limit = 50, cursor: Cursor = None):
    """History of one entity, or one day (UTC, default today). Newest first."""
    if bool(entity) != bool(entity_id):
        raise Unprocessable("entity and entity_id belong together")
    if entity:
        items, cur = app.store.query(f"AUDIT#{entity}#{entity_id}", limit=limit, cursor=cursor, forward=False)
    else:
        items, cur = app.store.query(f"AUDIT#DAY#{day or iso()[:10]}", index="g1", limit=limit, cursor=cursor, forward=False)
    return page([clean(i) for i in items], cur)
