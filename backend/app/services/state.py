"""Reads the operational state used for planning and for staleness checks."""
from __future__ import annotations

from collections import defaultdict
from datetime import timedelta

from ..errors import NotFound
from ..repositories.store import Store, from_item, to_item
from .core import clean, now

OPEN = ("proposed", "available", "claimed", "pickup_confirmed", "in_transit")     # planned or on the way
MOVING = ("pickup_confirmed", "in_transit")


class State:
    def __init__(self, store: Store, resources: tuple):
        self.s, self.resources = store, resources

    def all(self, type_: str) -> list[dict]:
        """CENTRE | SHELTER | VOLUNTEER master data (an index partition each, no table scan)."""
        return [clean(i) for i in self.s.query_all(f"TYPE#{type_}", index="g1")]

    def one(self, type_: str, id_: str) -> dict:
        i = self.s.get(f"{type_}#{id_}")
        if not i:
            raise NotFound(f"unknown {type_.lower()} {id_}")
        return i

    def inventory(self, centres: list[str]) -> dict[str, dict[str, dict]]:
        """All ledgers in one TransactGetItems call: a single consistent cut across centres."""
        keys = [(f"CENTRE#{c}", f"INV#{r}") for c in centres for r in self.resources]
        out: dict = defaultdict(dict)
        for k in range(0, len(keys), 100):
            r = self.s.c.transact_get_items(TransactItems=[{"Get": {"TableName": self.s.table, "Key": to_item({"pk": a, "sk": b})}} for a, b in keys[k:k + 100]])
            for x in r["Responses"]:
                if "Item" in x:
                    i = from_item(x["Item"])
                    out[i["centre_id"]][i["resource"]] = i
        return dict(out)

    def active_roots(self) -> list[dict]:
        return [r for r in self.s.query_all("ROOT#active", index="g2")]

    def assignments(self, root_id: str) -> list[dict]:
        return list(self.s.query_all(f"ROOT#{root_id}", "ASG#"))

    def _roots(self) -> list[dict]:
        """Active plans plus the loads volunteers reserved themselves today or yesterday."""
        return self.active_roots() + [{"root_id": f"DIRECT-{now() - timedelta(days=d):%Y%m%d}"} for d in (0, 1)]

    def current(self) -> list[dict]:
        return [a for r in self._roots() for a in self.assignments(r["root_id"])]

    def requests(self, shelter_id: str) -> list[dict]:
        return list(self.s.query_all(f"SHELTER#{shelter_id}", "REQ#"))

    def load(self, skip_root: str | None = None) -> dict:
        centres, shelters, vols = self.all("CENTRE"), self.all("SHELTER"), self.all("VOLUNTEER")
        requested, outstanding, committed, busy = defaultdict(int), defaultdict(int), defaultdict(int), set()
        for sh in shelters:
            for q in self.requests(sh["shelter_id"]):
                if q["status"] != "cancelled":
                    requested[sh["shelter_id"], q["resource"]] += q["requested_quantity"]
                    outstanding[sh["shelter_id"], q["resource"]] += q["outstanding_quantity"]
        for root in self._roots():
            if root["root_id"] == skip_root:
                continue
            for a in self.assignments(root["root_id"]):
                open_ = a["status"] in OPEN
                if open_ and a.get("volunteer_id"):
                    busy.add(a["volunteer_id"])
                if open_ or (a["status"] == "delivered" and a["destination_kind"] == "community_point"):
                    for r, n in a["items"].items():
                        committed[a["destination_id"], r] += n
        return {"centres": centres, "shelters": shelters, "volunteers": vols, "inventory": self.inventory([c["centre_id"] for c in centres]),
                "requested": dict(requested), "outstanding": dict(outstanding), "committed": dict(committed), "busy": busy}
