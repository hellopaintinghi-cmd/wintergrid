"""Atomic stock reservations. Stock, reservation, idempotency key, audit record and event commit together or not at all.

An expired reservation is released by an explicit transaction (sweeper or the next pickup attempt), never by TTL
deletion, because deleting the record would leave its stock locked.
"""
from __future__ import annotations

from ..errors import Conflict, Forbidden, InsufficientStock, InvalidTransition, NotFound, Unprocessable
from ..repositories.store import Store, Tx
from . import inventory as INV
from .core import COORDINATOR, OPERATOR, VOLUNTEER, Ctx, audit, clean, emit, idempotent, in_minutes, iso, new_id, system


def record(rid: str, centre_id: str, items: dict, expires_at: str, created_by: str, **kw) -> dict:
    t = iso()
    return {"pk": f"RESERVATION#{rid}", "sk": "META", "g1pk": f"CENTRE#{centre_id}#RES", "g1sk": f"active#{t}#{rid}", "g2pk": "RES#active", "g2sk": expires_at,
            "reservation_id": rid, "centre_id": centre_id, "items": items, "status": "active", "expires_at": expires_at, "created_at": t, "updated_at": t,
            "created_by": created_by, "version": 1, **kw}


def finish(tx: Tx, res: dict, status: str, extra_cond: str = "", vals: dict | None = None, frm: str = "active") -> None:
    """Conditional state change. Leaving 'active' also leaves the expiry index."""
    tx.update(res["pk"], set={"status": status, "updated_at": iso(), "g1sk": f"{status}#{res['created_at']}#{res['reservation_id']}", "g2pk": None, "g2sk": None},
              add={"version": 1}, cond="#status = :frm" + extra_cond, vals={":frm": frm, **(vals or {})},
              err=InvalidTransition(f"reservation {res['reservation_id']} is no longer {frm}"))


class Reservations:
    def __init__(self, store: Store, inv: INV.Inventory, ttl_min: int):
        self.s, self.inv, self.ttl = store, inv, ttl_min

    def get(self, rid: str) -> dict:
        r = self.s.get(f"RESERVATION#{rid}")
        if not r:
            raise NotFound(f"unknown reservation {rid}")
        return r

    def _allowed(self, ctx: Ctx, r: dict) -> None:
        ctx.need(COORDINATOR, OPERATOR, VOLUNTEER)
        if ctx.role == OPERATOR:
            ctx.centre(r["centre_id"])
        if ctx.role == VOLUNTEER and r["created_by"] != ctx.sub:
            raise Forbidden("this reservation belongs to someone else")

    def create(self, ctx: Ctx, centre_id: str, items: dict[str, int], key: str, ttl_min: int | None = None, note: str = "", extra=None) -> tuple[dict, bool]:
        """`extra(tx, rid)` lets a caller add writes (for example a delivery) to the same transaction."""
        ctx.need(COORDINATOR, OPERATOR, VOLUNTEER)
        if ctx.role == OPERATOR:
            ctx.centre(centre_id)
        q = self.inv.check(items)
        ttl = self.ttl if ttl_min is None else ttl_min
        if not 0 < ttl <= 24 * 60:
            raise Unprocessable("ttl_minutes must be between 1 and 1440")
        if not self.s.get(f"CENTRE#{centre_id}"):
            raise NotFound(f"unknown donation centre {centre_id}")

        def run(tx: Tx) -> dict:
            rid = new_id("RSV")
            for r, n in q.items():
                INV.move(tx, ctx, centre_id, r, {"available": -n, "reserved": n})
            rec = record(rid, centre_id, q, in_minutes(ttl), ctx.sub, note=note, kind="manual")
            more = extra(tx, rid) if extra else {}
            rec |= {k: more[k] for k in ("assignment_id",) if k in more}
            tx.put(rec)
            audit(tx, ctx, "reservation", rid, "reserved", {"centre_id": centre_id, "items": q, "expires_at": rec["expires_at"]})
            emit(tx, ctx, "ReservationCreated", {"reservation_id": rid, "centre_id": centre_id}, {"items": q})
            return clean(rec) | more
        try:
            return idempotent(self.s, ctx, "reserve", key, [centre_id, q, ttl_min, note], run)
        except InsufficientStock as e:
            t = Tx(self.s)                                   # the failed attempt is recorded, stock is untouched
            audit(t, ctx, "centre", centre_id, "reservation_rejected", {"items": q, "reason": e.code})
            emit(t, ctx, "ReservationFailed", {"centre_id": centre_id}, {"items": q, "reason": e.message})
            t.commit()
            raise

    def release_ops(self, tx: Tx, ctx: Ctx, res: dict, status: str, extra_cond: str = "", vals: dict | None = None) -> None:
        finish(tx, res, status, extra_cond, vals)           # first, so a repeated release is reported as such
        for r, n in res["items"].items():
            INV.move(tx, ctx, res["centre_id"], r, {"reserved": -n, "available": n})
        audit(tx, ctx, "reservation", res["reservation_id"], status, {"items": res["items"], "centre_id": res["centre_id"]})

    def cancel(self, ctx: Ctx, rid: str) -> dict:
        res = self.get(rid)
        self._allowed(ctx, res)
        if res.get("assignment_id"):
            raise Conflict("this stock belongs to a delivery; cancel the assignment instead", {"assignment_id": res["assignment_id"]})
        if res["status"] == "cancelled":
            return clean(res)                                # repeated cancel is harmless
        tx = Tx(self.s)
        self.release_ops(tx, ctx, res, "cancelled")
        try:
            tx.commit()
        except InvalidTransition:
            if self.get(rid)["status"] != "cancelled":
                raise
        return clean(self.get(rid))

    # ------------------------------------------------------------------ expiry
    def expire(self, res: dict, ctx: Ctx | None = None) -> bool:
        """Release one expired reservation. Safe to run twice or concurrently: the condition lets exactly one win."""
        ctx = ctx or system()
        tx = Tx(self.s)
        self.release_ops(tx, ctx, res, "expired", " AND #expires_at <= :now", {":now": iso()})
        a = res.get("assignment_id")
        if a:
            root, ship = a.rsplit(".", 1)
            tx.update(f"ROOT#{root}", f"ASG#{ship}", set={"status": "cancelled", "cancel_reason": "reservation_expired", "updated_at": iso(),
                                                         "g2pk": "ASSIGN#cancelled"}, add={"version": 1},
                      cond="#status IN (:a, :b, :c)", vals={":a": "available", ":b": "claimed", ":c": "proposed"}, err=InvalidTransition("delivery already started"))
        emit(tx, ctx, "ReservationExpired", {"reservation_id": res["reservation_id"], "centre_id": res["centre_id"]} | ({"assignment_id": a} if a else {}),
             {"items": res["items"], "created_by": res["created_by"]}, event_id=f"expired-{res['reservation_id']}")
        try:
            tx.commit()
            return True
        except Conflict:
            return False

    def sweep(self, limit: int = 200) -> dict:
        """Expire due reservations and warn about those expiring within 10 minutes."""
        due, _ = self.s.query("RES#active", index="g2", upto=iso(), limit=limit)
        done = sum(self.expire(r) for r in due if r["status"] == "active")
        warned = 0
        soon, _ = self.s.query("RES#active", index="g2", upto=in_minutes(10), limit=limit)
        for r in soon:
            if r.get("warned") or r["expires_at"] <= iso():
                continue
            tx = Tx(self.s)
            tx.update(r["pk"], set={"warned": True}, cond="#status = :a AND attribute_not_exists(#warned)", vals={":a": "active"})
            emit(tx, system(), "ReservationExpiring", {"reservation_id": r["reservation_id"], "centre_id": r["centre_id"]},
                 {"expires_at": r["expires_at"], "created_by": r["created_by"]}, event_id=f"expiring-{r['reservation_id']}")
            try:
                tx.commit()
                warned += 1
            except Conflict:
                pass
        return {"expired": done, "warned": warned}
