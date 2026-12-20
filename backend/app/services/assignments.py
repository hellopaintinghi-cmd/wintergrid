"""Delivery lifecycle.

    proposed ─(plan approved)▶ available ─claim▶ claimed ─pickup▶ pickup_confirmed ─depart▶ in_transit ─deliver▶ delivered
                                   ▲────volunteer cancels────┘                   └──────────fail──────────▶ failed
    available | claimed ─coordinator cancels or reservation expires▶ cancelled (stock released)

Stock follows the state in the same transaction: reserved → in_transit at pickup, in_transit → delivered at delivery.
"""
from __future__ import annotations

from ..errors import Conflict, Forbidden, InvalidTransition, NotFound, Unprocessable, VersionConflict
from ..repositories.store import Store, Tx
from . import inventory as INV
from . import reservations as RES
from .core import COORDINATOR, OPERATOR, SHELTER, VOLUNTEER, Ctx, audit, clean, emit, iso, now
from .plans import assignment_item, index
from .state import State

HOLD = ("claimed", "pickup_confirmed", "in_transit")
MAX_CODE_FAILURES = 5


class Assignments:
    def __init__(self, store: Store, state: State, reservations: RES.Reservations, load_units: dict):
        self.s, self.state, self.res, self.units = store, state, reservations, load_units

    def get(self, aid: str) -> dict:
        root, _, ship = aid.rpartition(".")
        a = self.s.get(f"ROOT#{root}", f"ASG#{ship}") if root and ship else None
        if not a:
            raise NotFound(f"unknown assignment {aid}")
        return a

    def view(self, ctx: Ctx, a: dict) -> dict:
        """Codes are shown only to the side that hands them over."""
        hide = ["code_failures"]
        if not (ctx.role == COORDINATOR or (ctx.role == OPERATOR and ctx.centre_id == a["centre_id"])):
            hide.append("pickup_code")
        if not (ctx.role == COORDINATOR or (ctx.role == SHELTER and ctx.shelter_id == a["destination_id"])):
            hide.append("delivery_code")
        v = clean(a, *hide)
        if ctx.role == VOLUNTEER:
            v["recommended_for_you"] = a.get("planned_volunteer_id") == ctx.volunteer_id
            v.pop("planned_volunteer_id", None)
        return v

    def _volunteer(self, ctx: Ctx) -> dict:
        ctx.need(VOLUNTEER)
        v = self.s.get(f"VOLUNTEER#{ctx.volunteer_id}")
        if not v:
            raise Forbidden("no volunteer profile is linked to this user")
        return v

    def _mine(self, ctx: Ctx, a: dict) -> None:
        if a.get("volunteer_id") != ctx.volunteer_id:
            raise Forbidden("this delivery is assigned to another volunteer")

    def _move(self, tx: Tx, a: dict, to: str, frm: tuple[str, ...], **set_) -> None:
        vol = set_.get("volunteer_id", a.get("volunteer_id"))
        tx.update(a["pk"], a["sk"], set={"status": to, "updated_at": iso(), **index(to, vol, a["assignment_id"]), **set_}, add={"version": 1},
                  cond="#version = :v AND #status IN (" + ", ".join(f":f{i}" for i in range(len(frm))) + ")", vals={":v": a["version"], **{f":f{i}": x for i, x in enumerate(frm)}},
                  err=InvalidTransition(f"{a['assignment_id']} was changed by someone else", {"assignment_id": a["assignment_id"]}))

    @staticmethod
    def _from(a: dict, *ok: str) -> None:
        if a["status"] not in ok:
            raise InvalidTransition(f"a delivery that is {a['status']} cannot do this; it must be {' or '.join(ok)}", {"assignment_id": a["assignment_id"], "status": a["status"]})

    # ------------------------------------------------------------------ claim
    def _active(self, v: dict) -> list[dict]:
        """The volunteer's current loads, read consistently (not from an index)."""
        keys = [(f"ROOT#{i.rpartition('.')[0]}", f"ASG#{i.rpartition('.')[2]}") for i in v.get("active", [])]
        return [a for a in self.s.get_many(keys).values() if a.get("volunteer_id") == v["volunteer_id"] and a["status"] in HOLD] if keys else []

    def _take(self, tx: Tx, v: dict, held: list[dict], aid: str) -> None:
        """Serialises claims per volunteer, so two parallel claims cannot both pass the overlap check."""
        tx.update(v["pk"], set={"active": [a["assignment_id"] for a in held] + [aid], "updated_at": iso()}, add={"claim_seq": 1}, cond="#claim_seq = :q AND #status = :a",
                  vals={":q": v["claim_seq"], ":a": "available"}, err=VersionConflict("you made another claim at the same time; retry", code="CLAIM_RACE"))

    def claim(self, ctx: Ctx, aid: str) -> dict:
        for attempt in range(5):
            try:
                return self._claim(ctx, aid)
            except VersionConflict as e:
                if e.code != "CLAIM_RACE" or attempt == 4:
                    raise

    def _claim(self, ctx: Ctx, aid: str) -> dict:
        v, a = self._volunteer(ctx), self.get(aid)
        if a["status"] == "claimed" and a.get("volunteer_id") == ctx.volunteer_id:
            return self.view(ctx, a)                      # repeated claim
        if a["status"] != "available":
            raise Conflict("this delivery is no longer available", {"assignment_id": aid, "status": a["status"]}, code="ALREADY_CLAIMED" if a["status"] in HOLD else "NOT_AVAILABLE")
        if v["status"] != "available":
            raise Forbidden(f"volunteer status is {v['status']}", code="NOT_ELIGIBLE")
        planned = a.get("planned_volunteer_id") == v["volunteer_id"]
        cap = a["planned_capacity"] if planned else v["vehicle_capacity_units"]
        if a["load_units"] > cap:
            raise Forbidden(f"the load ({a['load_units']} units) exceeds your vehicle capacity ({cap} units)", code="NOT_ELIGIBLE")
        held = self._active(v)
        clash = [h["assignment_id"] for h in held if h["root_id"] == a["root_id"] and h["pickup_min"] < a["delivery_min"] and a["pickup_min"] < h["delivery_min"]
                 and not (planned and h.get("planned_volunteer_id") == v["volunteer_id"])]      # loads of one verified route may overlap
        if clash:
            raise Conflict("this delivery overlaps with one you already hold", {"overlaps": clash}, code="SCHEDULE_CONFLICT")
        tx = Tx(self.s)
        self._move(tx, a, "claimed", ("available",), volunteer_id=v["volunteer_id"], claimed_at=iso(), claimed_by=ctx.sub)
        self._take(tx, v, held, aid)
        tx.check(f"ROOT#{a['root_id']}", "META", "#status = :r", {":r": "active"}, Conflict("the plan is being revised; try again shortly", code="PLAN_CHANGING"))
        tx.check(f"RESERVATION#{a['reservation_id']}", "META", "#status = :r AND #expires_at > :now", {":r": "active", ":now": iso()}, Conflict("the stock reservation has expired", code="RESERVATION_EXPIRED"))
        audit(tx, ctx, "assignment", aid, "claimed", {"volunteer_id": v["volunteer_id"]})
        emit(tx, ctx, "AssignmentClaimed", {"assignment_id": aid, "volunteer_id": v["volunteer_id"], "centre_id": a["centre_id"]}, {"user": ctx.sub})
        tx.commit()
        return self.view(ctx, self.get(aid))

    def direct(self, ctx: Ctx, centre_id: str, shelter_id: str, items: dict, key: str, ttl: int | None) -> tuple[dict, bool]:
        """A volunteer reserves stock for one shelter outside any plan ("blanket run"): reservation + claimed delivery in one transaction."""
        v, sh = self._volunteer(ctx), self.state.one("SHELTER", shelter_id)
        if v["status"] != "available":
            raise Forbidden(f"volunteer status is {v['status']}", code="NOT_ELIGIBLE")
        load = round(sum(self.units.get(r, 1.0) * n for r, n in items.items()), 2)
        held = self._active(v)
        on = sum(h["load_units"] for h in held if h["root_id"].startswith("DIRECT"))
        if load + on > v["vehicle_capacity_units"]:
            raise Forbidden(f"the load ({load + on} units) exceeds your vehicle capacity ({v['vehicle_capacity_units']} units)", code="NOT_ELIGIBLE")

        def extra(tx: Tx, rid: str) -> dict:
            root, today = f"DIRECT-{now():%Y%m%d}", f"{now():%Y-%m-%d}"
            a = {"shipment_id": rid[4:], "centre_id": centre_id, "destination_id": shelter_id, "destination_kind": "shelter", "zone_id": sh["zone_id"], "items": items, "load_units": load,
                 "priority": "unranked", "volunteer_id": v["volunteer_id"], "vehicle": v["vehicle_type"], "day": 1, "pickup_min": 0, "delivery_min": 0, "direct_road_km": None}
            i = assignment_item(root, "direct", a, rid, today, v["vehicle_capacity_units"], "claimed", volunteer_id=v["volunteer_id"], claimed_at=iso(), claimed_by=ctx.sub)
            i |= {"g1pk": f"VOLUNTEER#{v['volunteer_id']}#ASSIGN", "g1sk": f"claimed#{i['assignment_id']}"}
            tx.put(i)
            self._take(tx, v, held, i["assignment_id"])
            return {"assignment_id": i["assignment_id"]}
        return self.res.create(ctx, centre_id, items, key, ttl, f"direct delivery to {shelter_id}", extra)

    # ------------------------------------------------------------------ pickup, transit, delivery
    def _code(self, ctx: Ctx, a: dict, field: str, code: str | None) -> None:
        if a["code_failures"] >= MAX_CODE_FAILURES:
            raise Forbidden("too many wrong codes; staff must confirm this step", code="CODE_LOCKED")
        if code != a[field]:
            tx = Tx(self.s).update(a["pk"], a["sk"], add={"code_failures": 1})
            audit(tx, ctx, "assignment", a["assignment_id"], "wrong_code", {"step": field})
            tx.commit()
            raise Forbidden("the confirmation code is missing or wrong", code="WRONG_CODE")

    def pickup(self, ctx: Ctx, aid: str, code: str | None = None) -> dict:
        a = self.get(aid)
        if ctx.role == OPERATOR:
            ctx.centre(a["centre_id"])
        elif ctx.role == VOLUNTEER:
            self._mine(ctx, a)
        else:
            ctx.need(COORDINATOR)
        if a["status"] == "pickup_confirmed":
            return self.view(ctx, a)                      # repeated confirmation
        self._from(a, "claimed")
        if ctx.role == VOLUNTEER:
            self._code(ctx, a, "pickup_code", code)
        r = self.res.get(a["reservation_id"])
        if r["expires_at"] <= iso():
            self.res.expire(r)
            raise Conflict("the reservation expired and its stock was released", code="RESERVATION_EXPIRED")
        tx = Tx(self.s)
        self._move(tx, a, "pickup_confirmed", ("claimed",), picked_up_at=iso(), pickup_confirmed_by=ctx.sub)
        RES.finish(tx, r, "picked_up", " AND #expires_at > :now", {":now": iso()})
        for k, n in a["items"].items():
            INV.move(tx, ctx, a["centre_id"], k, {"reserved": -n, "in_transit": n})
        audit(tx, ctx, "assignment", aid, "pickup_confirmed", {"items": a["items"]})
        emit(tx, ctx, "PickupConfirmed", {"assignment_id": aid, "centre_id": a["centre_id"], "destination_id": a["destination_id"], "volunteer_id": a["volunteer_id"]})
        tx.commit()
        return self.view(ctx, self.get(aid))

    def depart(self, ctx: Ctx, aid: str) -> dict:
        a = self.get(aid)
        if ctx.role == VOLUNTEER:
            self._mine(ctx, a)
        else:
            ctx.need(COORDINATOR)
        if a["status"] == "in_transit":
            return self.view(ctx, a)
        self._from(a, "pickup_confirmed")
        tx = Tx(self.s)
        self._move(tx, a, "in_transit", ("pickup_confirmed",), departed_at=iso())
        audit(tx, ctx, "assignment", aid, "in_transit")
        tx.commit()
        return self.view(ctx, self.get(aid))

    def deliver(self, ctx: Ctx, aid: str, code: str | None = None) -> dict:
        for attempt in range(6):
            try:
                return self._deliver(ctx, aid, code)
            except VersionConflict:                       # a shelter request changed at the same moment
                if attempt == 5:
                    raise

    def _deliver(self, ctx: Ctx, aid: str, code: str | None) -> dict:
        a = self.get(aid)
        if ctx.role == SHELTER:
            ctx.shelter(a["destination_id"])
        elif ctx.role == VOLUNTEER:
            self._mine(ctx, a)
        else:
            ctx.need(COORDINATOR)
        if a["status"] == "delivered":
            return self.view(ctx, a)                      # repeated confirmation never counts twice
        self._from(a, "pickup_confirmed", "in_transit")
        if ctx.role == VOLUNTEER:
            self._code(ctx, a, "delivery_code", code)
        tx = Tx(self.s)
        self._move(tx, a, "delivered", ("pickup_confirmed", "in_transit"), delivered_at=iso(), delivery_confirmed_by=ctx.sub)
        RES.finish(tx, self.res.get(a["reservation_id"]), "consumed", frm="picked_up")
        for k, n in a["items"].items():
            INV.move(tx, ctx, a["centre_id"], k, {"in_transit": -n, "delivered": n})
        filled = self._fulfil(tx, a) if a["destination_kind"] == "shelter" else {}
        audit(tx, ctx, "assignment", aid, "delivered", {"items": a["items"], "requests": filled})
        emit(tx, ctx, "DeliveryCompleted", {"assignment_id": aid, "root_id": a["root_id"], "destination_id": a["destination_id"], "volunteer_id": a["volunteer_id"]}, {"items": a["items"]},
             event_id=f"delivered-{aid}")
        tx.commit()
        return self.view(ctx, self.get(aid))

    def _fulfil(self, tx: Tx, a: dict) -> dict:
        """Credit the delivery to the shelter's open requests, oldest deadline first."""
        out, left = {}, dict(a["items"])
        for q in sorted(self.state.requests(a["destination_id"]), key=lambda q: (q.get("deadline") or "9", q["created_at"])):
            n = min(left.get(q["resource"], 0), q["outstanding_quantity"]) if q["status"] in ("open", "partially_fulfilled") else 0
            if n <= 0:
                continue
            left[q["resource"]] -= n
            rest = q["outstanding_quantity"] - n
            st = "fulfilled" if rest == 0 else "partially_fulfilled"
            tx.update(q["pk"], q["sk"], set={"status": st, "outstanding_quantity": rest, "fulfilled_quantity": q["fulfilled_quantity"] + n, "updated_at": iso(),
                                            "g2pk": f"REQ#ZONE#{q['zone_id']}", "g2sk": f"{st}#{q['request_id']}"}, add={"version": 1},
                      cond="#version = :v", vals={":v": q["version"]}, err=VersionConflict("a shelter request changed"))
            out[q["request_id"]] = n
        return out

    # ------------------------------------------------------------------ cancel and failure
    def cancel(self, ctx: Ctx, aid: str, scope: str = "assignment", reason: str = "") -> dict:
        """Volunteer: hand a claimed load back (stock stays reserved). Coordinator: cancel it and release the stock."""
        a = self.get(aid)
        if ctx.role == VOLUNTEER:
            self._mine(ctx, a)
            self._from(a, "claimed")
            direct = a["root_id"].startswith("DIRECT")
            loads = [a] if scope == "assignment" else [h for h in self._active(self._volunteer(ctx)) if h["status"] == "claimed" and not h["root_id"].startswith("DIRECT")] or [a]
            tx = Tx(self.s)
            for x in loads[:40]:
                if direct:
                    self._move(tx, x, "cancelled", ("claimed",), cancel_reason=reason or "volunteer cancelled")
                    self.res.release_ops(tx, ctx, self.res.get(x["reservation_id"]), "cancelled")
                else:
                    self._move(tx, x, "available", ("claimed",), volunteer_id=None, claimed_at=None, claimed_by=None)
                audit(tx, ctx, "assignment", x["assignment_id"], "volunteer_cancelled", {"reason": reason, "scope": scope})
            if scope == "all_remaining":
                tx.update(f"VOLUNTEER#{ctx.volunteer_id}", set={"status": "unavailable", "updated_at": iso()}, add={"claim_seq": 1})
            emit(tx, ctx, "VolunteerCancelled", {"assignment_id": aid, "volunteer_id": ctx.volunteer_id, "root_id": a["root_id"]}, {"scope": scope, "reason": reason, "loads": len(loads[:40])})
            tx.commit()
            return self.view(ctx, self.get(aid))
        ctx.need(COORDINATOR)
        if a["status"] == "cancelled":
            return self.view(ctx, a)
        self._from(a, "available", "claimed")
        tx = Tx(self.s)
        self._move(tx, a, "cancelled", ("available", "claimed"), cancel_reason=reason or "coordinator cancelled")
        self.res.release_ops(tx, ctx, self.res.get(a["reservation_id"]), "cancelled")
        audit(tx, ctx, "assignment", aid, "cancelled", {"reason": reason})
        emit(tx, ctx, "DeliveryFailed", {"assignment_id": aid, "root_id": a["root_id"], "destination_id": a["destination_id"], "volunteer_id": a.get("volunteer_id")}, {"reason": reason, "outcome": "cancelled"})
        tx.commit()
        return self.view(ctx, self.get(aid))

    def fail(self, ctx: Ctx, aid: str, outcome: str, reason: str) -> dict:
        """Coordinator closes a delivery that left the centre but did not arrive: goods returned or lost."""
        ctx.need(COORDINATOR)
        a = self.get(aid)
        self._from(a, "pickup_confirmed", "in_transit")
        if outcome not in ("returned", "lost"):
            raise Unprocessable("outcome must be 'returned' or 'lost'")
        tx = Tx(self.s)
        self._move(tx, a, "failed", ("pickup_confirmed", "in_transit"), failure_reason=reason, failure_outcome=outcome)
        RES.finish(tx, self.res.get(a["reservation_id"]), f"closed_{outcome}", frm="picked_up")
        for k, n in a["items"].items():
            INV.move(tx, ctx, a["centre_id"], k, {"in_transit": -n, "available" if outcome == "returned" else "written_off": n})
        audit(tx, ctx, "assignment", aid, f"failed_{outcome}", {"reason": reason})
        emit(tx, ctx, "DeliveryFailed", {"assignment_id": aid, "root_id": a["root_id"], "destination_id": a["destination_id"], "volunteer_id": a["volunteer_id"]}, {"reason": reason, "outcome": outcome})
        tx.commit()
        return self.view(ctx, self.get(aid))

