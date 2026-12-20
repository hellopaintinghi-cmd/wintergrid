"""Publishes outbox records. A record leaves the pending index only after the bus accepted it.

Crash after publishing but before marking → the event is published again; consumers are idempotent.
"""
from __future__ import annotations

import json
import logging

from ..errors import Conflict
from ..repositories.store import Store, Tx
from ..services.core import iso

log = logging.getLogger("wintergrid.outbox")
MAX_ATTEMPTS = 8


class Outbox:
    def __init__(self, store: Store, send):
        self.s, self.send = store, send                    # send(event) raises if the bus did not accept it

    def publish(self, item: dict) -> bool:
        pk, n = item["pk"], item["attempts"] + 1
        try:
            self.send(item["event"])
        except Exception as e:
            dead = n >= MAX_ATTEMPTS
            log.warning("event %s attempt %d failed: %s", item["event"]["event_id"], n, type(e).__name__)
            self._mark(pk, {"attempts": n, "last_error": f"{type(e).__name__}: {e}"[:300], **({"g2pk": "OUTBOX#dead"} if dead else {})})
            return False
        self._mark(pk, {"attempts": n, "published_at": iso(), "g2pk": None, "g2sk": None})
        return True

    def _mark(self, pk: str, set_: dict) -> None:
        try:
            Tx(self.s).update(pk, set=set_, cond="attribute_not_exists(#published_at)").commit()
        except Conflict:
            pass                                           # another publisher finished first

    def drain(self, limit: int = 200) -> dict:
        items, _ = self.s.query("OUTBOX#pending", index="g2", limit=limit)
        ok = sum(self.publish(i) for i in items if "published_at" not in i)
        return {"published": ok, "failed": len(items) - ok}


def eventbridge_sender(bus: str, client):
    def send(ev: dict) -> None:
        r = client.put_events(Entries=[{"Source": "wintergrid", "DetailType": ev["event_type"], "Detail": json.dumps(ev), "EventBusName": bus}])
        if r["FailedEntryCount"]:                          # PutEvents can fail per entry without raising
            raise RuntimeError(r["Entries"][0].get("ErrorCode", "unknown"))
    return send
