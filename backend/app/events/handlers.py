"""Reactions to domain events. The same code runs behind EventBridge/SQS on AWS and behind the local dispatcher.

Delivery is at least once and unordered, so every handler is idempotent: notifications and jobs are keyed by the event
id, completion is a conditional write, and a processed marker skips duplicates cheaply.
"""
from __future__ import annotations

import logging

from ..errors import Conflict, Unprocessable
from ..repositories.store import Tx
from ..services.core import EVENT_TYPES, SCHEMA_VERSION, digest, iso, now, system

log = logging.getLogger("wintergrid.events")
REQUIRED = {"event_id", "event_type", "timestamp", "schema_version", "entities", "data", "versions", "correlation_id"}


def validate(ev: dict) -> None:
    missing = REQUIRED - set(ev)
    if missing:
        raise Unprocessable(f"event is missing {sorted(missing)}")
    if ev["event_type"] not in EVENT_TYPES:
        raise Unprocessable(f"unknown event type {ev['event_type']}")
    if ev["schema_version"].split(".")[0] != SCHEMA_VERSION.split(".")[0]:
        raise Unprocessable(f"unsupported schema version {ev['schema_version']}")


class Handlers:
    def __init__(self, app):
        self.a = app
        self.fault = None                                  # tests inject failures here

    def handle(self, ev: dict) -> str:
        validate(ev)
        mark = f"DONE#{ev['event_id']}"
        if self.a.store.get(mark):
            return "duplicate"
        if self.fault:
            self.fault(ev)
        fn = getattr(self, "on_" + ev["event_type"], None)
        if fn:
            fn(ev, ev["entities"], ev["data"], system(ev["correlation_id"]))
        try:
            Tx(self.a.store).put({"pk": mark, "sk": "META", "event_type": ev["event_type"], "at": iso(), "ttl": int(now().timestamp()) + 14 * 86400}).commit()
        except Conflict:
            return "duplicate"
        return "handled" if fn else "ignored"

    # ------------------------------------------------------------------ helpers
    def _coord(self) -> list[str]:
        return self.a.notifications.users("coordinator")

    def _replan(self, ev: dict, ctx, roots: list[dict], event: dict, reason: str) -> None:
        queued = {j["params"].get("root_id") for j in self.a.store.query_all("JOB#queued", index="g2") if j["kind"] == "reallocation" and j["params"]["event"]["type"] == "operational_refresh"}
        for r in roots:
            if event["type"] == "operational_refresh" and r["root_id"] in queued:
                continue                                   # a queued job will read the latest state anyway
            try:
                self.a.optimization.request_reallocation(ctx, r["root_id"], event, reason, job_id=f"JOB-r{digest([ev['event_id'], r['root_id']])[:15]}")
            except Conflict as e:
                if e.code != "NO_ACTIVE_PLAN":
                    raise

    # ------------------------------------------------------------------ operations
    def on_ShelterDemandChanged(self, ev, en, d, ctx):
        roots = [r for r in self.a.state.active_roots() if en["shelter_id"] in r["destinations"]]
        what = f"{en['shelter_id']} now needs {d['outstanding_after']} {d['resource'].replace('_', ' ')} (was {d['outstanding_before']})."
        self.a.notifications.push(self._coord(), ev, "shelter_demand_changed", "Shelter requirement changed", what, **en)
        big = abs(d["outstanding_after"] - d["outstanding_before"]) >= max(5, 0.05 * d["outstanding_before"])
        if big:
            self._replan(ev, ctx, roots, {"type": "operational_refresh"}, what)
        text = ("A revised plan was requested. Current deliveries stay as they are until a coordinator approves a change." if big and roots else
                "The change is recorded. It is too small to revise the active plan." if roots else "The change is recorded. No active plan serves this shelter yet, so the next plan will use it.")
        self.a.notifications.push(self.a.notifications.users("shelter_manager", en["shelter_id"]), ev, "request_recorded", "Request updated", f"{what} {text}", **en)

    def on_DonationRegistered(self, ev, en, d, ctx):
        if d["status"] == "received":                      # extra stock only matters where need is unmet
            roots = [r for r in self.a.state.active_roots() if r.get("unmet", 0) > 0]
            self._replan(ev, ctx, roots, {"type": "operational_refresh"}, f"{en['centre_id']} received a donation while need is unmet.")

    def on_InventoryUpdated(self, ev, en, d, ctx):
        if d.get("shortfall"):                             # loss reaches into stock that is already promised
            n = d["shortfall"]
            why = f"{en['centre_id']} lost {n} {d['resource'].replace('_', ' ')} that were reserved for deliveries."
            self.a.notifications.push(self._coord() + self.a.notifications.users("centre_operator", en["centre_id"]), ev, "potential_shortage", "Reserved stock lost", why, **en)
            self._replan(ev, ctx, self.a.state.active_roots(), {"type": "operational_refresh"}, why)

    def on_VolunteerCancelled(self, ev, en, d, ctx):
        self.a.notifications.push(self._coord(), ev, "volunteer_cancelled", "Volunteer cancelled", f"{en['volunteer_id']} returned {d['loads']} deliveries. {d['reason']}".strip(), **en)
        if d["scope"] == "all_remaining":
            self._replan(ev, ctx, self.a.state.active_roots(), {"type": "volunteer_cancelled", "volunteer_id": en["volunteer_id"]}, f"{en['volunteer_id']} is no longer available.")

    def on_ColdWaveForecastUpdated(self, ev, en, d, ctx):
        self._replan(ev, ctx, self.a.state.active_roots(), {"type": "demand_surge", "demand_factor": d["demand_factor"]}, f"Forecast demand changed by a factor of {d['demand_factor']}.")

    def on_RoadClosed(self, ev, en, d, ctx):
        self._replan(ev, ctx, self.a.state.active_roots(), {"type": "road_closed", "osm_way_ids": d["osm_way_ids"]}, "A road was reported closed.")

    def on_DeliveryCompleted(self, ev, en, d, ctx):
        self.a.notifications.push(self._coord() + self.a.notifications.users("shelter_manager", en["destination_id"]), ev, "delivery_status", "Delivery completed", f"{en['destination_id']} received {_items(d['items'])}.", **en)
        self.a.plans.complete_if_done(en["root_id"])

    def on_DeliveryFailed(self, ev, en, d, ctx):
        self.a.notifications.push(self._coord() + self.a.notifications.users("volunteer", en["volunteer_id"] or "-"), ev, "delivery_status", "Delivery stopped", f"{en['assignment_id']}: {d['outcome']}. {d['reason']}", **en)
        self.a.plans.complete_if_done(en["root_id"])

    def on_PickupConfirmed(self, ev, en, d, ctx):
        self.a.notifications.push(self.a.notifications.users("shelter_manager", en["destination_id"]), ev, "delivery_status", "Delivery on its way", f"{en['assignment_id']} left {en['centre_id']}.", **en)

    def on_AssignmentClaimed(self, ev, en, d, ctx):
        self.a.notifications.push([d["user"], *self.a.notifications.users("centre_operator", en["centre_id"])], ev, "assignment_claimed", "Delivery claimed", f"{en['volunteer_id']} will collect {en['assignment_id']}.", **en)

    # ------------------------------------------------------------------ reservations
    def on_ReservationCreated(self, ev, en, d, ctx):
        self.a.notifications.push([ev["actor"]], ev, "reservation_success", "Stock reserved", f"{_items(d['items'])} at {en['centre_id']}.", **en)

    def on_ReservationFailed(self, ev, en, d, ctx):
        self.a.notifications.push([ev["actor"]], ev, "reservation_failed", "Reservation failed", d["reason"], **en)

    def on_ReservationExpiring(self, ev, en, d, ctx):
        self.a.notifications.push([d["created_by"]], ev, "reservation_expiring", "Reservation expires soon", f"Pick up before {d['expires_at']}.", **en)

    def on_ReservationExpired(self, ev, en, d, ctx):
        self.a.notifications.push([d["created_by"]] + self._coord(), ev, "reservation_expired", "Reservation expired", f"{_items(d['items'])} at {en['centre_id']} are available again.", **en)
        if en.get("assignment_id") and not en["assignment_id"].startswith("DIRECT"):
            root = en["assignment_id"].rpartition(".")[0]
            self._replan(ev, ctx, [r for r in self.a.state.active_roots() if r["root_id"] == root], {"type": "operational_refresh"}, "A delivery lost its reservation.")

    # ------------------------------------------------------------------ plans and jobs
    def on_OptimizationCompleted(self, ev, en, d, ctx):
        if d["kind"] == "optimization":
            p = self.a.plans.get(en["plan_id"])
            self.a.notifications.push([d["requested_by"]], ev, "optimization_completed", "Plan ready for review", f"{p['plan_id']}: {p['summary']['coverage']:.0%} of need covered.", **en)
            if p["summary"]["critical_zone_resource_pairs"] or p["summary"]["total_unmet"] > 0:
                self.a.notifications.push(self._coord(), ev, "potential_shortage", "Potential shortage", f"{p['summary']['total_unmet']:.0f} items cannot be supplied in plan {p['plan_id']}.", **en)

        elif not en.get("plan_id"):                         # proposals notify through ReallocationProposed
            self.a.notifications.push(self._coord(), ev, "reallocation_no_change", "No better plan found", d.get("explanation", ""), **en)

    def on_OptimizationFailed(self, ev, en, d, ctx):
        self.a.notifications.push([d["requested_by"]] if d["requested_by"] != "system" else self._coord(), ev, "optimization_failed", "Planning failed", d.get("error", ""), **en)

    def on_PlanApproved(self, ev, en, d, ctx):
        planned = {a["planned_volunteer_id"] for a in self.a.state.assignments(en["root_id"]) if a["status"] in ("proposed", "available") and a["plan_id"] == en["plan_id"]}
        changed = {c["volunteer_id"] for c in self.a.blobs.get(self.a.plans.get(en["plan_id"])["changes_key"])["modify"]}
        for v in sorted(planned | changed):
            self.a.notifications.push(self.a.notifications.users("volunteer", v), ev, "new_assignment", "Deliveries suggested for you", "Open your list to review and claim them.", volunteer_id=v, plan_id=en["plan_id"])

    def on_PlanFailed(self, ev, en, d, ctx):
        self.a.notifications.push(self._coord(), ev, "plan_failed", "Plan could not be reserved", f"{d['reason']}. All partial reservations were released.", **en)

    def on_ReallocationProposed(self, ev, en, d, ctx):
        self.a.notifications.push(self._coord(), ev, "reallocation_proposed", "Revised plan needs your approval", d["explanation"], **en)


def _items(i: dict) -> str:
    return ", ".join(f"{n} {r.replace('_', ' ')}" for r, n in i.items())
