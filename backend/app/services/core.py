"""Shared building blocks: request context, time, ids, audit, outbox events and idempotency."""
from __future__ import annotations

import hashlib
import json
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from ..errors import Conflict, Forbidden, Unprocessable
from ..repositories.store import Store, Tx

COORDINATOR, OPERATOR, SHELTER, VOLUNTEER = ROLES = ("coordinator", "centre_operator", "shelter_manager", "volunteer")
DATA_STATUS = "simulation_based"


def now() -> datetime:
    return datetime.now(timezone.utc)


def iso(t: datetime | None = None) -> str:
    return (t or now()).astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def in_minutes(m: float) -> str:
    return iso(now() + timedelta(minutes=m))


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:16]}"


def digest(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def code6() -> str:
    return f"{secrets.randbelow(10 ** 6):06d}"


@dataclass
class Ctx:
    """Who is acting, and on behalf of which request."""
    sub: str
    role: str
    org_id: str = ""
    centre_id: str | None = None
    shelter_id: str | None = None
    volunteer_id: str | None = None
    name: str = ""
    correlation_id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def need(self, *roles: str) -> None:
        if self.role != "system" and self.role not in roles:
            raise Forbidden(f"this action requires role {' or '.join(roles)}")

    def centre(self, centre_id: str) -> None:
        """Operators may only act on their own centre; coordinators on any."""
        self.need(COORDINATOR, OPERATOR)
        if self.role == OPERATOR and self.centre_id != centre_id:
            raise Forbidden("this donation centre belongs to another organisation")

    def shelter(self, shelter_id: str) -> None:
        self.need(COORDINATOR, SHELTER)
        if self.role == SHELTER and self.shelter_id != shelter_id:
            raise Forbidden("this shelter belongs to another organisation")


def system(correlation_id: str | None = None) -> Ctx:
    return Ctx(sub="system", role="system", correlation_id=correlation_id or uuid.uuid4().hex)


def clean(item: dict | None, *hide: str) -> dict | None:
    """Strip storage keys before returning a record."""
    if item is None:
        return None
    return {k: v for k, v in item.items() if k not in {"pk", "sk", "g1pk", "g1sk", "g2pk", "g2sk", "ttl", *hide}}


# ------------------------------------------------------------------------------------------------ audit and outbox
def audit(tx: Tx, ctx: Ctx, entity: str, entity_id: str, action: str, details: dict | None = None) -> None:
    t, i = iso(), uuid.uuid4().hex[:12]
    tx.put({"pk": f"AUDIT#{entity}#{entity_id}", "sk": f"{t}#{i}", "g1pk": f"AUDIT#DAY#{t[:10]}", "g1sk": f"{t}#{i}", "audit_id": i, "at": t,
            "entity": entity, "entity_id": entity_id, "action": action, "actor": ctx.sub, "role": ctx.role,
            "correlation_id": ctx.correlation_id, "details": details or {}})


EVENT_TYPES = ("DonationRegistered", "InventoryUpdated", "ShelterDemandChanged", "ShelterCapacityChanged", "VolunteerCancelled", "ReservationCreated",
               "ReservationFailed", "ReservationExpiring", "ReservationExpired", "OptimizationRequested", "OptimizationCompleted", "OptimizationFailed", "PlanApproved", "PlanRejected",
               "PlanFailed", "AssignmentClaimed", "PickupConfirmed", "DeliveryCompleted", "DeliveryFailed", "ColdWaveForecastUpdated", "RoadClosed", "ReallocationRequired", "ReallocationProposed")
SCHEMA_VERSION = "1.0"


def emit(tx: Tx, ctx: Ctx, type_: str, entities: dict, data: dict | None = None, versions: dict | None = None, event_id: str | None = None) -> str:
    """Transactional outbox: the event is stored in the same transaction as the change it describes."""
    if type_ not in EVENT_TYPES:
        raise ValueError(f"unknown event type {type_}")
    t, i = iso(), event_id or uuid.uuid4().hex
    ev = {"event_id": i, "event_type": type_, "timestamp": t, "schema_version": SCHEMA_VERSION, "entities": entities, "data": data or {},
          "versions": versions or {}, "correlation_id": ctx.correlation_id, "actor": ctx.sub}
    tx.put({"pk": f"OUTBOX#{i}", "sk": "META", "g2pk": "OUTBOX#pending", "g2sk": t, "event": ev, "attempts": 0, "created_at": t,
            "ttl": int(now().timestamp()) + 14 * 86400})
    return i


# ------------------------------------------------------------------------------------------------ idempotency
class _Replay(Exception):
    pass


def _replayed() -> Conflict:
    return Conflict("idempotency key was used concurrently", code="IDEMPOTENT_REPLAY")


def idempotent(store: Store, ctx: Ctx, operation: str, key: str | None, body: dict, fn) -> tuple[dict, bool]:
    """Run fn(tx) → response and commit it together with a record of the key.

    Same key + same body returns the stored response (replayed=True) and changes nothing.
    Same key + different body is rejected. Because the key record is part of the transaction, two simultaneous
    requests with one key can never both take effect.
    """
    if key is None:
        tx = Tx(store)
        out = fn(tx)
        tx.commit()
        return out, False
    if not 8 <= len(key) <= 128:
        raise Unprocessable("Idempotency-Key must have 8 to 128 characters")
    pk, h = f"IDEMP#{ctx.sub}#{operation}#{key}", digest(body)

    def stored():
        r = store.get(pk)
        if r is None:
            return None
        if r["request_hash"] != h:
            raise Unprocessable("this Idempotency-Key was already used with a different request", code="IDEMPOTENCY_KEY_REUSED")
        return json.loads(r["response"])

    old = stored()
    if old is not None:
        return old, True
    tx = Tx(store)
    try:
        out = fn(tx)
        tx.put({"pk": pk, "sk": "META", "request_hash": h, "response": json.dumps(out), "created_at": iso(),
                "ttl": int(now().timestamp()) + 48 * 3600}, err=_replayed())
        # The key is checked first: a replay must win over a business error caused by its own first attempt.
        tx.ops.insert(0, tx.ops.pop())
        tx.err.insert(0, tx.err.pop())
        tx.commit()
        return out, False
    except Conflict:
        old = stored()                        # a twin request may have committed while this one was running
        if old is not None:
            return old, True
        raise
