"""Inventory ledger. One item per centre and resource, changed only by balanced, conditional deltas.

    received_total = available + reserved + in_transit + delivered + unavailable + written_off        (always)
    on-site stock  = available + reserved + unavailable
`incoming` (confirmed but not yet received) is tracked beside the books and joins them on receipt.
`pending_loss` is damaged stock that was already promised to deliveries. It cannot leave `reserved` without breaking those
promises, so it is written off from the next units that become available (revised plan, cancellation or donation).
"""
from __future__ import annotations

from ..errors import Conflict, DomainError, InsufficientStock, NotFound, Unprocessable, VersionConflict
from ..repositories.store import Store, Tx
from .core import Ctx, audit, clean, emit, idempotent, iso, system

ON_BOOKS = ("available", "reserved", "in_transit", "delivered", "unavailable", "written_off")
BUCKETS = (*ON_BOOKS, "incoming", "pending_loss", "received_total")


def key(centre_id: str, resource: str) -> tuple[str, str]:
    return f"CENTRE#{centre_id}", f"INV#{resource}"


def new_item(centre_id: str, resource: str, available: int, org_id: str = "") -> dict:
    pk, sk = key(centre_id, resource)
    return {"pk": pk, "sk": sk, "centre_id": centre_id, "resource": resource, "org_id": org_id, **dict.fromkeys(BUCKETS, 0),
            "available": available, "received_total": available, "version": 1, "updated_at": iso(), "data_type": "synthetic"}


def conserved(i: dict) -> bool:
    return i["received_total"] == sum(i[b] for b in ON_BOOKS) and all(i[b] >= 0 for b in BUCKETS)


def move(tx: Tx, ctx: Ctx, centre_id: str, resource: str, delta: dict[str, int], expected_version: int | None = None) -> None:
    """Add a balanced change to the transaction. It fails as a whole if any bucket would go below zero."""
    delta = {b: int(q) for b, q in delta.items() if q}
    if set(delta) - set(BUCKETS):
        raise ValueError(f"unknown bucket in {delta}")
    if sum(delta.get(b, 0) for b in ON_BOOKS) != delta.get("received_total", 0):
        raise ValueError(f"unbalanced inventory change {delta}")
    cond, vals = ["attribute_exists(#pk)"], {}
    for b, q in delta.items():
        if q < 0:
            cond.append(f"#{b} >= :min_{b}")
            vals[f":min_{b}"] = -q
    err: DomainError = InsufficientStock(f"{centre_id} does not have enough {resource}", {"centre_id": centre_id, "resource": resource,
                                                                                         "requested": {b: -q for b, q in delta.items() if q < 0}})
    if expected_version is not None:
        cond.append("#version = :ver")
        vals[":ver"] = expected_version
        err = VersionConflict(f"{resource} at {centre_id} changed or is too low; reload and retry", {"expected_version": expected_version})
    pk, sk = key(centre_id, resource)
    tx.update(pk, sk, set={"updated_at": iso(), "updated_by": ctx.sub}, add={**delta, "version": 1}, cond=" AND ".join(cond), vals=vals, err=err)


def view(i: dict) -> dict:
    return clean(i) | {"total_stock": i["available"] + i["reserved"] + i["unavailable"], "conserved": conserved(i)}


class Inventory:
    def __init__(self, store: Store, resources: tuple):
        self.s, self.resources = store, resources

    def items(self, centre_id: str) -> list[dict]:
        return list(self.s.query_all(f"CENTRE#{centre_id}", "INV#"))

    def list(self, centre_id: str) -> list[dict]:
        if not self.s.get(f"CENTRE#{centre_id}"):
            raise NotFound(f"unknown donation centre {centre_id}")
        return [view(i) for i in self.items(centre_id)]

    def check(self, items: dict[str, int]) -> dict[str, int]:
        bad = set(items) - set(self.resources)
        if bad:
            raise Unprocessable(f"unsupported resources: {sorted(bad)}", {"supported": list(self.resources)})
        q = {r: int(n) for r, n in items.items() if n}
        if not q or min(q.values()) < 0:
            raise Unprocessable("at least one positive quantity is required")
        return q

    def donate(self, ctx: Ctx, centre_id: str, items: dict[str, int], status: str, note: str, key_: str | None) -> tuple[dict, bool]:
        """status: 'received' (now in stock) or 'incoming' (confirmed, not yet here)."""
        ctx.centre(centre_id)
        q = self.check(items)

        def run(tx: Tx) -> dict:
            for r, n in q.items():
                move(tx, ctx, centre_id, r, {"available": n, "received_total": n} if status == "received" else {"incoming": n})
            audit(tx, ctx, "centre", centre_id, f"donation_{status}", {"items": q, "note": note})
            e = emit(tx, ctx, "DonationRegistered", {"centre_id": centre_id}, {"items": q, "status": status})
            return {"centre_id": centre_id, "items": q, "status": status, "event_id": e}
        try:
            return idempotent(self.s, ctx, "donate", key_, [centre_id, q, status], run)
        except InsufficientStock:
            raise NotFound(f"{centre_id} has no ledger for one of these resources") from None

    ADJUST = {"damage": lambda n: {"available": -n, "unavailable": n}, "restore": lambda n: {"available": n, "unavailable": -n},
              "write_off": lambda n: {"unavailable": -n, "written_off": n}, "receive_incoming": lambda n: {"incoming": -n, "available": n, "received_total": n},
              "cancel_incoming": lambda n: {"incoming": -n}, "count_up": lambda n: {"available": n, "received_total": n},
              "count_down": lambda n: {"available": -n, "written_off": n}}

    def adjust(self, ctx: Ctx, centre_id: str, resource: str, action: str, quantity: int, expected_version: int | None, reason: str, key_: str | None) -> tuple[dict, bool]:
        ctx.centre(centre_id)
        self.check({resource: quantity})
        if action == "report_loss":
            return self._loss(ctx, centre_id, resource, quantity, reason, key_)
        d = self.ADJUST[action](quantity)

        def run(tx: Tx) -> dict:
            move(tx, ctx, centre_id, resource, d, expected_version)
            audit(tx, ctx, "centre", centre_id, f"inventory_{action}", {"resource": resource, "delta": d, "reason": reason})
            emit(tx, ctx, "InventoryUpdated", {"centre_id": centre_id}, {"resource": resource, "action": action, "available_change": d.get("available", 0)})
            return {"centre_id": centre_id, "resource": resource, "action": action, "quantity": quantity, "delta": d}
        return idempotent(self.s, ctx, "adjust", key_, [centre_id, resource, action, quantity, expected_version], run)

    def _loss(self, ctx: Ctx, centre_id: str, resource: str, quantity: int, reason: str, key_: str | None) -> tuple[dict, bool]:
        """Goods are gone (flood, theft). Free stock is written off now; a loss of promised stock triggers replanning."""
        i = self.s.get(*key(centre_id, resource))
        if not i:
            raise NotFound(f"{centre_id} has no ledger for {resource}")
        if quantity > i["available"] + i["reserved"] - i["pending_loss"]:
            raise Unprocessable("the loss is larger than the stock on site")
        free = min(quantity, i["available"])
        d = {"available": -free, "written_off": free, "pending_loss": quantity - free}

        def run(tx: Tx) -> dict:
            move(tx, ctx, centre_id, resource, d, i["version"])
            audit(tx, ctx, "centre", centre_id, "inventory_loss", {"resource": resource, "delta": d, "reason": reason})
            emit(tx, ctx, "InventoryUpdated", {"centre_id": centre_id}, {"resource": resource, "action": "report_loss", "available_change": -free, "shortfall": quantity - free})
            return {"centre_id": centre_id, "resource": resource, "action": "report_loss", "quantity": quantity, "delta": d}
        return idempotent(self.s, ctx, "adjust", key_, [centre_id, resource, "report_loss", quantity], run)

    def settle_losses(self, ledgers: dict) -> int:
        """Write off pending losses from stock that has become available."""
        n = 0
        for by in ledgers.values():
            for i in by.values():
                k = min(i["pending_loss"], i["available"])
                if k > 0:
                    ctx, tx = system(), Tx(self.s)
                    move(tx, ctx, i["centre_id"], i["resource"], {"available": -k, "written_off": k, "pending_loss": -k}, i["version"])
                    audit(tx, ctx, "centre", i["centre_id"], "pending_loss_settled", {"resource": i["resource"], "quantity": k})
                    try:
                        tx.commit()
                        n += k
                    except DomainError:
                        pass                              # changed meanwhile; the next sweep tries again
        return n
