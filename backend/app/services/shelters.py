"""Shelter capacity and verified resource requests."""
from __future__ import annotations

from ..errors import NotFound, Unprocessable, VersionConflict
from ..repositories.store import Store, Tx
from .core import Ctx, audit, clean, emit, idempotent, iso, new_id
from .state import State


def request_item(shelter: dict, resource: str, quantity: int, priority: str, deadline: str | None, created_by: str, rid: str | None = None, **kw) -> dict:
    t, rid = iso(), rid or new_id(f"REQ-{shelter['shelter_id']}")
    return {"pk": f"SHELTER#{shelter['shelter_id']}", "sk": f"REQ#{rid}", "g2pk": f"REQ#ZONE#{shelter['zone_id']}", "g2sk": f"open#{rid}", "request_id": rid,
            "shelter_id": shelter["shelter_id"], "zone_id": shelter["zone_id"], "resource": resource, "requested_quantity": quantity, "fulfilled_quantity": 0,
            "external_quantity": 0, "outstanding_quantity": quantity, "priority": priority, "deadline": deadline, "status": "open", "source": "verified_shelter_request",
            "created_by": created_by, "created_at": t, "updated_at": t, "version": 1, **kw}


class Shelters:
    def __init__(self, store: Store, state: State, resources: tuple):
        self.s, self.state, self.resources = store, state, resources

    def detail(self, shelter_id: str) -> dict:
        sh = clean(self.state.one("SHELTER", shelter_id))
        return sh | {"free_beds": sh["capacity_beds"] - sh["current_occupancy"], "requests": [clean(q) for q in self.state.requests(shelter_id)]}

    def update(self, ctx: Ctx, shelter_id: str, changes: dict, version: int) -> dict:
        ctx.shelter(shelter_id)
        sh = self.state.one("SHELTER", shelter_id)
        new = {**{k: sh[k] for k in ("capacity_beds", "current_occupancy", "operating_status")}, **changes}
        if new["current_occupancy"] > new["capacity_beds"]:
            raise Unprocessable("occupancy cannot exceed capacity")
        tx = Tx(self.s)
        tx.update(sh["pk"], set={**changes, "updated_at": iso()}, add={"version": 1}, cond="#version = :v", vals={":v": version},
                  err=VersionConflict("the shelter was changed by someone else; reload and retry", {"expected_version": version, "current_version": sh["version"]}))
        audit(tx, ctx, "shelter", shelter_id, "updated", {"changes": changes})
        emit(tx, ctx, "ShelterCapacityChanged", {"shelter_id": shelter_id}, {"changes": changes, "free_beds": new["capacity_beds"] - new["current_occupancy"]})
        tx.commit()
        return self.detail(shelter_id)

    def request(self, ctx: Ctx, shelter_id: str, resource: str, quantity: int, priority: str, deadline: str | None, key: str | None) -> tuple[dict, bool]:
        ctx.shelter(shelter_id)
        if resource not in self.resources:
            raise Unprocessable(f"unsupported resource {resource}", {"supported": list(self.resources)})
        sh = self.state.one("SHELTER", shelter_id)

        def run(tx: Tx) -> dict:
            q = request_item(sh, resource, quantity, priority, deadline, ctx.sub)
            tx.put(q)
            audit(tx, ctx, "shelter", shelter_id, "request_created", {"request_id": q["request_id"], "resource": resource, "quantity": quantity})
            emit(tx, ctx, "ShelterDemandChanged", {"shelter_id": shelter_id, "request_id": q["request_id"]}, {"resource": resource, "outstanding_before": 0, "outstanding_after": quantity}, {"request_version": 1})
            return clean(q)
        return idempotent(self.s, ctx, "request", key, [shelter_id, resource, quantity, priority, deadline], run)

    def find(self, request_id: str) -> dict:
        parts = request_id.split("-")
        q = self.s.get(f"SHELTER#{parts[1]}", f"REQ#{request_id}") if len(parts) >= 3 else None
        if not q:
            raise NotFound(f"unknown request {request_id}")
        return q

    def change(self, ctx: Ctx, request_id: str, version: int, requested: int | None = None, received_elsewhere: int | None = None, cancel: bool = False, priority: str | None = None,
               deadline: str | None = None) -> dict:
        """`received_elsewhere`: goods that reached the shelter outside WinterGrid (added to the running total)."""
        q = self.find(request_id)
        ctx.shelter(q["shelter_id"])
        req = q["requested_quantity"] if requested is None else requested
        ext = q["external_quantity"] + (received_elsewhere or 0)
        out = 0 if cancel else max(0, req - q["fulfilled_quantity"] - ext)
        st = "cancelled" if cancel else "fulfilled" if out == 0 else "partially_fulfilled" if q["fulfilled_quantity"] + ext else "open"
        new = {"requested_quantity": req, "external_quantity": ext, "outstanding_quantity": out, "status": st, "updated_at": iso(), "g2sk": f"{st}#{request_id}"}
        new |= {k: v for k, v in (("priority", priority), ("deadline", deadline)) if v is not None}
        tx = Tx(self.s)
        tx.update(q["pk"], q["sk"], set=new, add={"version": 1}, cond="#version = :v AND #status <> :c", vals={":v": version, ":c": "cancelled"},
                  err=VersionConflict("the request was changed or cancelled; reload and retry", {"expected_version": version, "current_version": q["version"], "status": q["status"]}))
        audit(tx, ctx, "shelter", q["shelter_id"], "request_changed", {"request_id": request_id, "outstanding": [q["outstanding_quantity"], out], "requested": [q["requested_quantity"], req], "received_elsewhere": received_elsewhere or 0})
        if out != q["outstanding_quantity"]:
            emit(tx, ctx, "ShelterDemandChanged", {"shelter_id": q["shelter_id"], "request_id": request_id},
                 {"resource": q["resource"], "outstanding_before": q["outstanding_quantity"], "outstanding_after": out}, {"request_version": version + 1})
        tx.commit()
        return clean(self.find(request_id))
