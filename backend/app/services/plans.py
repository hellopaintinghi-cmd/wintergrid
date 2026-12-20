"""Plan lifecycle and the bounded reservation workflow.

    pending_approval ──approve──▶ reserving ──all batches ok──▶ approved ──▶ completed | superseded
          │ reject                    │ any conflict
          ▼                           ▼
       rejected                  compensating ──batches undone──▶ failed

A plan may need more than the 100 writes one DynamoDB transaction allows. It is split into batches per donation
centre; each batch is atomic and leaves a durable marker. Loads stay `proposed` (nobody can claim them) until every
batch has committed and the plan is `approved`. A conflict undoes all committed batches. A crash is resumed by
`recover()`, which repeats the same deterministic batches. The same workflow applies approved reallocations.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone

from ..errors import Conflict, DomainError, InsufficientStock, InvalidTransition, NotFound, VersionConflict
from ..repositories.store import Store, Tx
from . import inventory as INV
from . import reservations as RES
from .core import COORDINATOR, Ctx, audit, clean, code6, emit, in_minutes, iso, now, system
from .state import MOVING, OPEN, State

IST = timezone(timedelta(hours=5, minutes=30))
BATCH, MODIFY = 45, 90
ACTIVE = ("approved",)


def plan_item(plan_id: str, kind: str, root: str, version: int, created_by: str, **kw) -> dict:
    t = iso()
    return {"pk": f"PLAN#{plan_id}", "sk": "META", "g1pk": f"PLAN#BY#{created_by}", "g1sk": f"pending_approval#{t}#{plan_id}", "g2pk": f"PLAN#{kind}",
            "g2sk": f"pending_approval#{t}#{plan_id}", "plan_id": plan_id, "kind": kind, "root_id": root, "version": version, "status": "pending_approval",
            "created_by": created_by, "created_at": t, "updated_at": t, "rev": 1, "data_status": "simulation_based", **kw}


def clock_time(start_date: str, minute: float) -> str:
    return iso(datetime.fromisoformat(start_date).replace(tzinfo=IST) + timedelta(minutes=float(minute)))


def assignment_item(root: str, plan_id: str, a: dict, rid: str, start_date: str, capacity: float, status: str = "proposed", **kw) -> dict:
    t = iso()
    return {"pk": f"ROOT#{root}", "sk": f"ASG#{a['shipment_id']}", "g2pk": f"ASSIGN#{status}", "g2sk": f"{t}#{root}.{a['shipment_id']}",
            "assignment_id": f"{root}.{a['shipment_id']}", "root_id": root, "plan_id": plan_id, "shipment_id": a["shipment_id"], "centre_id": a["centre_id"],
            "destination_id": a["destination_id"], "destination_kind": a["destination_kind"], "zone_id": a["zone_id"], "items": {r: n for r, n in a["items"].items() if n},
            "load_units": a["load_units"], "priority": a["priority"], "planned_volunteer_id": a["volunteer_id"], "planned_vehicle": a["vehicle"], "planned_capacity": capacity,
            "day": a["day"], "pickup_min": a["pickup_min"], "delivery_min": a["delivery_min"], "planned_pickup": clock_time(start_date, a["pickup_min"]),
            "planned_delivery": clock_time(start_date, a["delivery_min"]), "direct_road_km": a["direct_road_km"], "status": status, "reservation_id": rid,
            "pickup_code": code6(), "delivery_code": code6(), "code_failures": 0, "version": 1, "created_at": t, "updated_at": t, **kw}


def index(to: str, vol: str | None, aid: str) -> dict:
    """Index keys of a delivery for its status and current volunteer."""
    return {"g2pk": f"ASSIGN#{to}", "g1pk": f"VOLUNTEER#{vol}#ASSIGN" if vol else None, "g1sk": f"{to}#{aid}" if vol else None}


class Plans:
    def __init__(self, store: Store, blobs, state: State, settings):
        self.s, self.b, self.state, self.cfg = store, blobs, state, settings
        self.fault = None                                 # tests inject crashes here: fault(stage)

    def get(self, plan_id: str) -> dict:
        p = self.s.get(f"PLAN#{plan_id}")
        if not p:
            raise NotFound(f"unknown plan {plan_id}")
        return p

    def _status(self, tx: Tx, p: dict, to: str, frm: tuple[str, ...], **extra) -> None:
        key = f"{to}#{p['created_at']}#{p['plan_id']}"
        tx.update(p["pk"], set={"status": to, "updated_at": iso(), "g1sk": key, "g2sk": key, **extra}, add={"rev": 1},
                  cond="#status IN (" + ", ".join(f":f{i}" for i in range(len(frm))) + ")", vals={f":f{i}": x for i, x in enumerate(frm)},
                  err=InvalidTransition(f"plan {p['plan_id']} is not {' or '.join(frm)}", {"plan_id": p["plan_id"]}))

    # ------------------------------------------------------------------ staleness
    def staleness(self, p: dict) -> list[str]:
        """Material changes since the plan was computed. An empty list means it may be approved."""
        why, doc = [], self.b.get(p["changes_key"])
        if iso(now() - timedelta(hours=self.cfg.plan_max_age_h)) > p["created_at"]:
            why.append(f"the plan is older than {self.cfg.plan_max_age_h} h")
        net: dict = defaultdict(int)
        for c in doc["new"]:
            for r, n in c["items"].items():
                net[c["centre_id"], r] += n
        for c in doc["cancel"]:
            for r, n in c["items"].items():
                net[c["centre_id"], r] -= n
        inv = self.state.inventory(sorted({c for c, _ in net}))
        for (c, r), n in sorted(net.items()):
            if n > inv[c][r]["available"] - inv[c][r]["pending_loss"]:
                why.append(f"{c} now has {max(0, inv[c][r]['available'] - inv[c][r]['pending_loss'])} {r} available, the plan needs {n}")
        st, live = self.state.load(skip_root=p["root_id"]), {}
        arrived: dict = defaultdict(int)
        if p["kind"] == "reallocation":                    # deliveries made since then are progress, not a change of need
            live = {a["shipment_id"]: a for a in self.state.assignments(p["root_id"])}
            for a in live.values():
                for r, n in a["items"].items():
                    arrived[a["destination_id"], r] += n if a["status"] == "delivered" else 0
        for k, was in doc["basis"]["outstanding"].items():
            d, r = k.split("|")
            got = st["outstanding"].get((d, r), 0) - st["committed"].get((d, r), 0) + arrived[d, r]
            if abs(got - was) > max(10, 0.1 * was):
                why.append(f"{d} now needs {got} {r}, the plan assumed {was}")
        if p["kind"] == "reallocation":
            root = self.s.get(f"ROOT#{p['root_id']}")
            if root["plan_id"] != p["parent_plan_id"]:
                why.append("another revision of this plan was approved first")
            moved = [c["shipment_id"] for c in doc["cancel"] + doc["modify"] if live[c["shipment_id"]]["status"] not in ("available", "claimed")]
            if moved:
                why.append(f"{len(moved)} affected deliveries have started or ended since ({', '.join(moved[:3])})")
        return why

    # ------------------------------------------------------------------ approve / reject
    def approve(self, ctx: Ctx, plan_id: str, acknowledge_hypothetical: bool = False, note: str = "") -> dict:
        ctx.need(COORDINATOR)
        p = self.get(plan_id)
        if p["status"] == "approved":
            return clean(p)                               # repeated approval is harmless
        if p["status"] != "pending_approval":
            raise InvalidTransition(f"plan {plan_id} is {p['status']}")
        if p.get("hypothetical") and not acknowledge_hypothetical:
            raise Conflict("this plan is based on a hypothetical scenario; set acknowledge_hypothetical to reserve real stock for it", code="HYPOTHETICAL_PLAN")
        why = self.staleness(p)
        if why:
            raise Conflict("the situation changed since this plan was computed; create a new plan", {"reasons": why}, code="PLAN_STALE")
        tx = Tx(self.s)
        self._status(tx, p, "reserving", ("pending_approval",), approved_by=ctx.sub, approval_note=note)
        if p["kind"] == "reallocation":                   # no new claims while commitments are being changed
            tx.update(f"ROOT#{p['root_id']}", set={"status": "changing"}, cond="#status = :a AND #plan_id = :p", vals={":a": "active", ":p": p["parent_plan_id"]},
                      err=VersionConflict("another revision is being applied"))
        audit(tx, ctx, "plan", plan_id, "approval_started", {"note": note, "kind": p["kind"]})
        tx.commit()
        return self.reserve(ctx, plan_id)

    def reject(self, ctx: Ctx, plan_id: str, reason: str) -> dict:
        ctx.need(COORDINATOR)
        p = self.get(plan_id)
        tx = Tx(self.s)
        self._status(tx, p, "rejected", ("pending_approval",), rejection_reason=reason)
        audit(tx, ctx, "plan", plan_id, "rejected", {"reason": reason})
        emit(tx, ctx, "PlanRejected", {"plan_id": plan_id}, {"reason": reason})
        tx.commit()
        return clean(self.get(plan_id))

    # ------------------------------------------------------------------ batches
    @staticmethod
    def batches(doc: dict) -> list[dict]:
        out, by = [], defaultdict(list)
        for kind in ("cancel", "new"):                    # within a centre, stock is released before it is reserved
            for c in doc[kind]:
                by[c["centre_id"]].append((kind, c))
        for centre in sorted(by):
            for k in range(0, len(by[centre]), BATCH):
                part = by[centre][k:k + BATCH]
                out.append({"centre_id": centre, "new": [c for t, c in part if t == "new"], "cancel": [c for t, c in part if t == "cancel"], "modify": []})
        for k in range(0, len(doc["modify"]), MODIFY):
            out.append({"centre_id": None, "new": [], "cancel": [], "modify": doc["modify"][k:k + MODIFY]})
        return out

    def _stock(self, tx: Tx, ctx: Ctx, b: dict, sign: int = 1, new: bool = True, cancel: bool = True) -> None:
        net: dict = defaultdict(int)
        for c in (b["new"] if new else []):
            for r, n in c["items"].items():
                net[r] += n * sign
        for c in (b["cancel"] if cancel else []):
            for r, n in c["items"].items():
                net[r] -= n * sign
        for r, n in net.items():
            if n:
                d = {"available": -n, "reserved": n}
                if n < 0 and sign > 0:                    # released units first cover stock already reported lost
                    i = self.s.get(*INV.key(b["centre_id"], r))
                    k = min(i["pending_loss"], i["available"] - n)
                    d |= {"available": -n - k, "written_off": k, "pending_loss": -k}
                INV.move(tx, ctx, b["centre_id"], r, d)

    def _apply(self, ctx: Ctx, p: dict, doc: dict, n: int, b: dict) -> None:
        tx, rid = Tx(self.s), lambda sid: f"RSV-{p['plan_id']}-{sid}"
        tx.check(p["pk"], "META", "#status = :s", {":s": "reserving"}, InvalidTransition(f"plan {p['plan_id']} is no longer reserving"))
        self._stock(tx, ctx, b)
        undo = {}
        ttl = in_minutes(60 * (p["horizon_hours"] + 12))
        for c in b["new"]:
            tx.put(RES.record(rid(c["shipment_id"]), c["centre_id"], c["items"], ttl, p["approved_by"], kind="plan", plan_id=p["plan_id"],
                              assignment_id=f"{p['root_id']}.{c['shipment_id']}"))
            tx.put(assignment_item(p["root_id"], p["plan_id"], c, rid(c["shipment_id"]), p["plan_start_date"], c["capacity"]))
        live = self.s.get_many([(f"ROOT#{p['root_id']}", f"ASG#{c['shipment_id']}") for c in b["cancel"] + b["modify"]]) if b["cancel"] or b["modify"] else {}
        held = {":x1": "available", ":x2": "claimed"}
        for c in b["cancel"]:
            a = live[f"ROOT#{p['root_id']}", f"ASG#{c['shipment_id']}"]
            undo[c["shipment_id"]] = {k: a.get(k) for k in ("status", "volunteer_id", "reservation_id")}
            RES.finish(tx, self.s.get(f"RESERVATION#{a['reservation_id']}"), "released")
            tx.update(a["pk"], a["sk"], set={"status": "cancelled", **index("cancelled", a.get("volunteer_id"), a["assignment_id"]), "cancel_reason": f"reallocation {p['plan_id']}", "updated_at": iso()}, add={"version": 1},
                      cond="#status IN (:x1, :x2) AND #version = :v", vals={**held, ":v": a["version"]}, err=VersionConflict(f"{a['assignment_id']} changed during approval"))
        for c in b["modify"]:
            a = live[f"ROOT#{p['root_id']}", f"ASG#{c['shipment_id']}"]
            same = a.get("volunteer_id") == c["volunteer_id"] and a["status"] == "claimed"
            new = {"planned_volunteer_id": c["volunteer_id"], "planned_vehicle": c["vehicle"], "planned_capacity": c["capacity"], "day": c["day"], "pickup_min": c["pickup_min"],
                   "delivery_min": c["delivery_min"], "planned_pickup": clock_time(p["plan_start_date"], c["pickup_min"]), "planned_delivery": clock_time(p["plan_start_date"], c["delivery_min"])}
            if not same:
                new |= {"status": "proposed", "volunteer_id": None, **index("proposed", None, a["assignment_id"])}
            undo[c["shipment_id"]] = {k: a.get(k) for k in (*new, "status", "volunteer_id", "g1pk", "g1sk", "g2pk")}
            tx.update(a["pk"], a["sk"], set={**new, "updated_at": iso()}, add={"version": 1}, cond="#status IN (:x1, :x2) AND #version = :v", vals={**held, ":v": a["version"]},
                      err=VersionConflict(f"{a['assignment_id']} changed during approval"))
        tx.put({"pk": p["pk"], "sk": f"BATCH#{n:04d}", "status": "reserved", "centre_id": b["centre_id"], "undo": undo, "at": iso(),
                "counts": {k: len(b[k]) for k in ("new", "cancel", "modify")}}, err=Conflict("batch already applied", code="BATCH_DONE"))
        audit(tx, ctx, "plan", p["plan_id"], "batch_reserved", {"batch": n, "centre_id": b["centre_id"], "new": len(b["new"]), "cancelled": len(b["cancel"]), "modified": len(b["modify"])})
        tx.commit()

    def reserve(self, ctx: Ctx, plan_id: str) -> dict:
        """Run or resume the reservation workflow. Idempotent: finished batches are skipped."""
        p = self.get(plan_id)
        doc = self.b.get(p["changes_key"])
        todo = self.batches(doc)
        done = {i["sk"] for i in self.s.query_all(p["pk"], "BATCH#")}
        try:
            for n, b in enumerate(todo):
                if f"BATCH#{n:04d}" in done:
                    continue
                if self.fault:
                    self.fault(f"batch:{n}")
                try:
                    self._apply(ctx, p, doc, n, b)
                except Conflict as e:
                    if not self.s.get(p["pk"], f"BATCH#{n:04d}"):
                        raise e                           # a real conflict, not a parallel resume that already did this batch
        except InvalidTransition:
            if self.get(plan_id)["status"] in ("approved", "completed"):
                return clean(self.get(plan_id))
            raise
        except Conflict as e:
            self.compensate(ctx, plan_id, e)
            raise Conflict("the plan could not be reserved in full; every partial reservation was released", {"plan_id": plan_id, "cause": e.message, **e.details}, code="PLAN_RESERVATION_FAILED") from None
        self._finalise(ctx, p, doc, len(todo))
        self.activate(p["root_id"])
        return clean(self.get(plan_id))

    def _finalise(self, ctx: Ctx, p: dict, doc: dict, n_batches: int) -> None:
        tx = Tx(self.s)
        self._status(tx, p, "approved", ("reserving",), approved_at=iso(), batches=n_batches)
        root = {"status": "active", "plan_id": p["plan_id"], "activated": False, "destinations": doc["destinations"], "unmet": p["summary"]["total_unmet"], "updated_at": iso(),
                "horizon_hours": p["horizon_hours"], "plan_start_date": p["plan_start_date"], "g2pk": "ROOT#active", "g2sk": p["root_id"]}
        if p["kind"] == "reallocation":
            tx.update(f"ROOT#{p['root_id']}", set=root, cond="#status = :c", vals={":c": "changing"})
            old = self.get(p["parent_plan_id"])
            self._status(tx, old, "superseded", ("approved",), superseded_by=p["plan_id"])
            audit(tx, ctx, "plan", old["plan_id"], "superseded", {"by": p["plan_id"]})
        else:
            tx.put({"pk": f"ROOT#{p['root_id']}", "sk": "META", "root_id": p["root_id"], "created_at": iso(), **root})
        audit(tx, ctx, "plan", p["plan_id"], "approved", {"batches": n_batches, "new": len(doc["new"]), "cancelled": len(doc["cancel"]), "modified": len(doc["modify"])})
        emit(tx, ctx, "PlanApproved", {"plan_id": p["plan_id"], "root_id": p["root_id"]}, {"new": len(doc["new"]), "cancelled": len(doc["cancel"]), "modified": len(doc["modify"])},
             {"plan_version": p["version"]}, event_id=f"approved-{p['plan_id']}")
        try:
            tx.commit()
        except InvalidTransition:
            if self.get(p["plan_id"])["status"] != "approved":
                raise

    def activate(self, root_id: str) -> int:
        """Open the loads of a fully reserved plan for claiming. Repeatable after a crash."""
        root, n = self.s.get(f"ROOT#{root_id}"), 0
        if not root or root["status"] != "active" or root.get("activated"):
            return 0
        if self.fault:
            self.fault("activate")
        wait = [a for a in self.state.assignments(root_id) if a["status"] == "proposed"]
        for k in range(0, len(wait), 90):
            tx = Tx(self.s)
            for a in wait[k:k + 90]:
                tx.update(a["pk"], a["sk"], set={"status": "available", "g2pk": "ASSIGN#available", "updated_at": iso()}, add={"version": 1}, cond="#status = :p", vals={":p": "proposed"})
            tx.commit()
            n += len(tx)
        self.s.transact(*_one(self.s, f"ROOT#{root_id}", {"activated": True}, "#plan_id = :p", {":p": root["plan_id"]}))
        return n

    def compensate(self, ctx: Ctx, plan_id: str, cause: DomainError | None = None) -> None:
        """Undo every committed batch, then mark the plan failed. Idempotent."""
        p = self.get(plan_id)
        if p["status"] == "reserving":
            tx = Tx(self.s)
            self._status(tx, p, "compensating", ("reserving",), failure=(cause.message if cause else "interrupted"))
            audit(tx, ctx, "plan", plan_id, "compensation_started", {"cause": cause.message if cause else "interrupted"})
            tx.commit()
        elif p["status"] != "compensating":
            return
        todo, lost = self.batches(self.b.get(p["changes_key"])), []
        for m in self.s.query_all(p["pk"], "BATCH#"):
            if m["status"] != "reserved":
                continue
            b = todo[int(m["sk"][6:])]
            for with_cancel in (True, False):             # second try: stock of cancelled loads was taken meanwhile
                tx = Tx(self.s)
                self._undo(tx, ctx, p, b, m, with_cancel)
                try:
                    tx.commit()
                    if not with_cancel:
                        lost += [c["shipment_id"] for c in b["cancel"]]
                    break
                except InsufficientStock:
                    if not with_cancel:
                        raise
        tx = Tx(self.s)
        self._status(tx, p, "failed", ("compensating",), unrestored=lost)
        if p["kind"] == "reallocation":
            tx.update(f"ROOT#{p['root_id']}", set={"status": "active", "activated": False}, cond="#status = :c", vals={":c": "changing"})
        audit(tx, ctx, "plan", plan_id, "compensated", {"unrestored": lost})
        emit(tx, ctx, "PlanFailed", {"plan_id": plan_id}, {"reason": p.get("failure") or (cause.message if cause else "interrupted"), "unrestored": lost}, event_id=f"failed-{plan_id}")
        tx.commit()
        if p["kind"] == "reallocation":
            self.activate(p["root_id"])

    def _undo(self, tx: Tx, ctx: Ctx, p: dict, b: dict, marker: dict, with_cancel: bool) -> None:
        root = f"ROOT#{p['root_id']}"
        self._stock(tx, ctx, b, -1, cancel=with_cancel)
        for c in b["new"]:
            RES.finish(tx, self.s.get(f"RESERVATION#RSV-{p['plan_id']}-{c['shipment_id']}"), "released")
            tx.update(root, f"ASG#{c['shipment_id']}", set={"status": "cancelled", "g2pk": "ASSIGN#cancelled", "cancel_reason": "plan not approved in full", "updated_at": iso()},
                      add={"version": 1}, cond="#status = :p", vals={":p": "proposed"})
        for c in (b["cancel"] if with_cancel else []):
            u = marker["undo"][c["shipment_id"]]
            r = self.s.get(f"RESERVATION#{u['reservation_id']}")
            tx.update(r["pk"], set={"status": "active", "g1sk": f"active#{r['created_at']}#{r['reservation_id']}", "g2pk": "RES#active", "g2sk": r["expires_at"], "updated_at": iso()},
                      add={"version": 1}, cond="#status = :r", vals={":r": "released"})
            tx.update(root, f"ASG#{c['shipment_id']}", set={"status": u["status"], "volunteer_id": u["volunteer_id"], **index(u["status"], u["volunteer_id"], f"{p['root_id']}.{c['shipment_id']}"), "cancel_reason": None, "updated_at": iso()},
                      add={"version": 1}, cond="#status = :c", vals={":c": "cancelled"})
        for c in b["modify"]:
            tx.update(root, f"ASG#{c['shipment_id']}", set={**marker["undo"][c["shipment_id"]], "updated_at": iso()}, add={"version": 1})
        tx.update(p["pk"], marker["sk"], set={"status": "compensated"}, cond="#status = :r", vals={":r": "reserved"})

    # ------------------------------------------------------------------ recovery and completion
    def recover(self, older_than_s: int | None = None) -> dict:
        """Resume plans left in an intermediate state by a crash."""
        cut, out = iso(now() - timedelta(seconds=self.cfg.stuck_after_s if older_than_s is None else older_than_s)), {"resumed": 0, "compensated": 0, "activated": 0}
        for kind in ("optimization", "reallocation"):
            for p in list(self.s.query_all(f"PLAN#{kind}", "reserving#", index="g2")):
                if p["updated_at"] <= cut:
                    try:
                        self.reserve(system(), p["plan_id"])
                        out["resumed"] += 1
                    except Conflict:
                        out["compensated"] += 1
            for p in list(self.s.query_all(f"PLAN#{kind}", "compensating#", index="g2")):
                if p["updated_at"] <= cut:
                    self.compensate(system(), p["plan_id"])
                    out["compensated"] += 1
        for r in self.state.active_roots():
            if not r.get("activated") and r["updated_at"] <= cut:
                out["activated"] += self.activate(r["root_id"])
        return out

    def complete_if_done(self, root_id: str) -> bool:
        root = self.s.get(f"ROOT#{root_id}")
        if not root or root["status"] != "active" or any(a["status"] in OPEN for a in self.state.assignments(root_id)):
            return False
        ctx, tx = system(), Tx(self.s)
        self._status(tx, self.get(root["plan_id"]), "completed", ("approved",), completed_at=iso())
        tx.update(root["pk"], set={"status": "completed", "g2pk": "ROOT#completed", "updated_at": iso()}, cond="#status = :a", vals={":a": "active"})
        audit(tx, ctx, "plan", root["plan_id"], "completed")
        try:
            tx.commit()
        except Conflict:
            return False
        return True


def _one(store: Store, pk: str, set_: dict, cond: str, vals: dict) -> tuple[list, list]:
    tx = Tx(store).update(pk, set=set_, cond=cond, vals=vals)
    return tx.ops, tx.err


__all__ = ["Plans", "plan_item", "assignment_item", "clock_time", "MOVING", "OPEN", "IST"]
