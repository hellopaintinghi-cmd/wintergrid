"""In-app notifications (DynamoDB) and optional operational e-mail through SNS."""
from __future__ import annotations

import json
import logging

from ..errors import NotFound
from ..repositories.store import Store, Tx
from .core import clean, iso, now

log = logging.getLogger("wintergrid.notify")
EXTERNAL = {"optimization_completed", "reallocation_proposed", "plan_failed", "potential_shortage"}


class Notifications:
    def __init__(self, store: Store, publisher=None):
        self.s, self.publish = store, publisher        # publisher(subject, message) or None

    def users(self, role: str, entity: str | None = None) -> list[str]:
        return [u["sub"] for u in self.s.query_all(f"USERS#{role}", (entity + "#") if entity else "", index="g1")]

    def push(self, subs: list[str], event: dict, type_: str, title: str, body: str, **entities) -> None:
        """Keyed by event, so a redelivered event cannot notify twice."""
        nid = f"{event['timestamp']}~{event['event_id'][-24:]}~{type_}"
        new = 0
        for sub in dict.fromkeys(subs):
            if sub == "system" or self.s.get(f"USER#{sub}", f"NOTIF#{nid}", consistent=True):
                continue
            Tx(self.s).put({"pk": f"USER#{sub}", "sk": f"NOTIF#{nid}", "notification_id": nid, "type": type_, "title": title, "body": body, "entities": entities,
                            "read": False, "created_at": event["timestamp"], "correlation_id": event["correlation_id"], "ttl": int(now().timestamp()) + 90 * 86400}, cond="").commit()
            new += 1
        if new and type_ in EXTERNAL and self.publish:
            try:
                self.publish(f"WinterGrid: {title}"[:100], json.dumps({"title": title, "body": body, "entities": entities, "data_status": "simulation_based"}))
            except Exception:                              # e-mail is best effort; the in-app copy is already stored
                log.exception("external notification failed")

    def list(self, sub: str, limit: int, cursor: str | None) -> tuple[list[dict], str | None]:
        items, cur = self.s.query(f"USER#{sub}", "NOTIF#", limit=limit, cursor=cursor, forward=False)
        return [clean(i) for i in items], cur

    def read(self, sub: str, nid: str) -> dict:
        if not self.s.get(f"USER#{sub}", f"NOTIF#{nid}"):
            raise NotFound("unknown notification")
        Tx(self.s).update(f"USER#{sub}", f"NOTIF#{nid}", set={"read": True, "read_at": iso()}).commit()
        return clean(self.s.get(f"USER#{sub}", f"NOTIF#{nid}"))
