"""Job runners that turn live operations into proposed plans. They never touch stock."""
from __future__ import annotations

from datetime import datetime

from ..errors import Conflict, Unprocessable
from ..repositories.store import Store, Tx
from .core import Ctx, audit, emit, iso, now, system
from .intelligence import PLAN_RESOURCES, Intelligence, free
from .jobs import Jobs
from .plans import IST, Plans, plan_item
from .state import MOVING, State

BASELINES = ("fcfs", "nearest_centre", "proportional", "greedy_vulnerability")
KEEP = ("shipment_id", "centre_id", "destination_id", "zone_id", "items", "load_units", "priority", "volunteer_id", "vehicle", "day", "pickup_min", "delivery_min", "direct_road_km")
SUMMARY = ("total_need", "total_delivered", "total_unmet", "coverage", "min_zone_coverage", "mean_zone_coverage", "critical_zone_resource_pairs", "coverage_disparity", "vulnerability_weighted_unmet",
           "road_km", "duty_hours", "volunteers_used", "assignments", "routes", "beds_needed", "beds_placed", "runtime_seconds", "unmet_by_resource", "allocated_by_resource", "verified_feasible")
LABEL = "Simulation-based proposal. Delivered means planned for delivery until a delivery is confirmed."


def _pick(m: dict) -> dict:
    return {k: round(v, 4) if isinstance(v, float) else v for k, v in m.items() if k in SUMMARY}


class Optimization:
    def __init__(self, store: Store, blobs, state: State, intel: Intelligence, plans: Plans, jobs: Jobs):
        self.s, self.b, self.state, self.ai, self.plans, self.jobs = store, blobs, state, intel, plans, jobs
        jobs.runners |= {"optimization": self.run_optimization, "reallocation": self.run_reallocation}

    # ------------------------------------------------------------------ new plan
    def run_optimization(self, job: dict, stage) -> dict:
        q = job["params"]
        stage("reading_operations", 5)
        st = self.state.load()
        stage("forecasting", 10)
        fc, weather = self.ai.frame(q.get("issuance_date"), q.get("scenario"), q.get("weather") == "live")
        sid = (q.get("scenario") or {}).get("id") or ("live_weather" if q.get("weather") == "live" else "baseline")
        plan_st = self.ai.what_if(st, q.get("scenario"))              # hypothetical stock and beds; approval still checks real stock
        snap = self.ai.snapshot(plan_st, q["horizon"], q["demand_mode"], q["demand_source"], fc, sid)
        if not sum(sum(d.need.values()) for d in snap.destinations):
            raise Unprocessable("nothing to plan: no outstanding need", code="NO_OUTSTANDING_NEED")
        stage("allocating_and_routing", 20)
        plan = self.ai.optimise(snap, q["strategy"])
        base = {}
        if q.get("include_baselines"):
            for i, b in enumerate(BASELINES):
                stage(f"baseline_{b}", 50 + 10 * i)
                base[b] = _pick(self.ai.baseline(b, snap))
        stage("saving", 92)
        pid = job["job_id"].replace("JOB", "PLN", 1)
        before = self.ai.before(plan_st, q["horizon"], fc)
        short = self.ai.shortages(plan_st, q["horizon"], None, fc)
        kinds, caps = {d.destination_id: d.kind for d in snap.destinations}, {c.volunteer_id: c.capacity for c in plan.crews}
        changes = {"new": [{k: a[k] for k in KEEP} | {"destination_kind": kinds[a["destination_id"]], "capacity": caps[a["volunteer_id"]]} for a in plan.assignments], "cancel": [], "modify": [],
                   "destinations": sorted({a["destination_id"] for a in plan.assignments} | {d.destination_id for d in snap.destinations if d.kind == "shelter"}),
                   "basis": {"outstanding": self._basis(st), "delivered": {}, "read_at": iso()}}
        return self._save(job, pid, "optimization", pid, 1, plan, changes, before, {"baselines": base, "selected": _pick(plan.metrics), "shortages_before": short["summary"]},
                          hypothetical=bool(q.get("scenario")), scenario=q.get("scenario"), weather=weather, demand_source=q["demand_source"], demand_note=q.get("demand_note", ""))

    @staticmethod
    def _basis(st: dict) -> dict:
        return {f"{sh['shelter_id']}|{r}": st["outstanding"].get((sh["shelter_id"], r), 0) - st["committed"].get((sh["shelter_id"], r), 0) for sh in st["shelters"] for r in PLAN_RESOURCES}

    def _save(self, job: dict, pid: str, kind: str, root: str, version: int, plan, changes: dict, before: dict | None, comparison: dict, **kw) -> dict:
        if self.s.get(f"PLAN#{pid}"):                      # a retry after the plan was stored
            return {"plan_id": pid}
        s, k = plan.snapshot, f"plans/{pid}/"
        for name, obj in self.ai.layers(plan, before).items():
            self.b.put(k + f"{name}.json", obj)
        self.b.put(k + "engine.json", self.ai.dump(plan))
        self.b.put(k + "details.json", [{**d, "shipment_id": d["shipment_id"]} for d in self.ai.details(plan)])
        self.b.put(k + "unmet.json", self.ai.opt.explain_unmet(plan))
        self.b.put(k + "comparison.json", comparison)
        self.b.put(k + "changes.json", changes)
        item = plan_item(pid, kind, root, version, job["created_by"], job_id=job["job_id"], strategy=plan.strategy, horizon_hours=s.horizon_hours, plan_start_date=s.plan_start_date,
                         demand_mode=s.demand_mode, engine_plan_id=plan.plan_id, snapshot_id=s.snapshot_id, summary=_pick(plan.metrics), solver_status=plan.solver["allocation_status"],
                         warnings=(s.warnings + plan.notes)[:20], blob_prefix=k, changes_key=k + "changes.json", label=LABEL, **{a: b for a, b in kw.items() if b is not None})
        ctx, tx = Ctx(job["created_by"], "system", correlation_id=job.get("correlation_id") or job["job_id"]), Tx(self.s)
        tx.put(item)
        audit(tx, ctx, "plan", pid, "proposed", {"job_id": job["job_id"], "kind": kind})
        if plan.metrics["critical_zone_resource_pairs"]:
            audit(tx, ctx, "plan", pid, "potential_shortage", {"critical_zone_resource_pairs": plan.metrics["critical_zone_resource_pairs"]})
        if kind == "reallocation":
            emit(tx, ctx, "ReallocationProposed", {"plan_id": pid, "root_id": root}, {k2: comparison[k2] for k2 in ("counts", "explanation")}, event_id=f"proposed-{pid}")
        tx.commit()
        return {"plan_id": pid}

    # ------------------------------------------------------------------ reallocation
    def request_reallocation(self, ctx: Ctx, root_id: str, event: dict, reason: str, job_id: str | None = None, key: str | None = None) -> tuple[dict, bool]:
        root = self.s.get(f"ROOT#{root_id}")
        if not root or root["status"] != "active":
            raise Conflict("there is no active plan to revise", {"root_id": root_id}, code="NO_ACTIVE_PLAN")
        params = {"root_id": root_id, "event": event, "reason": reason}
        if job_id:                                         # triggered by an event: the id makes redelivery harmless
            if self.s.get(f"JOB#{job_id}"):
                return {"job_id": job_id}, True
            tx = Tx(self.s)
            j = self.jobs.add(tx, ctx, "reallocation", params, job_id, correlation_id=ctx.correlation_id)
            emit(tx, ctx, "ReallocationRequired", {"root_id": root_id, "job_id": job_id}, {"reason": reason}, event_id=f"required-{job_id}")
            tx.commit()
            return j, False
        return self.jobs.submit(ctx, "reallocation", params, key, correlation_id=ctx.correlation_id)

    def plan_clock(self, p: dict, live: list[dict]) -> tuple[float, str]:
        """Minutes since the plan's first midnight. Plans for past demo dates use the latest started pickup instead of real time."""
        real = (now() - datetime.fromisoformat(p["plan_start_date"]).replace(tzinfo=IST)).total_seconds() / 60
        if 0 <= real < p["horizon_hours"] * 60:
            return real, "real_time"
        if real < 0:
            return 0.0, "before_start"
        started = [a["pickup_min"] for a in live if a["status"] in (*MOVING, "delivered")]
        return (max(started) // 1 + 1 if started else 0.0), "demo_clock"

    def run_reallocation(self, job: dict, stage) -> dict:
        q = job["params"]
        stage("reading_operations", 5)
        root = self.s.get(f"ROOT#{q['root_id']}")
        if not root or root["status"] not in ("active",):
            raise Conflict("the plan is no longer active", code="NO_ACTIVE_PLAN")
        parent = self.plans.get(root["plan_id"])
        old = self.ai.restore(self.b.get(parent["blob_prefix"] + "engine.json"))
        live = {a["shipment_id"]: a for a in self.state.assignments(q["root_id"])}
        st = self.state.load(skip_root=q["root_id"])
        actual = {k: "completed" if a["status"] == "delivered" else "in_transit" if a["status"] in MOVING else "proposed" for k, a in live.items()}
        void = {a["shipment_id"] for a in old.assignments if live.get(a["shipment_id"], {"status": "cancelled"})["status"] in ("cancelled", "failed")}
        now_min, clock = self.plan_clock(parent, list(live.values()))
        snap = old.snapshot.model_copy(deep=True)
        ours: dict = {}
        delivered: dict = {}
        for a in old.assignments:
            if a["shipment_id"] in void:
                continue
            for r, n in a["items"].items():
                ours[a["centre_id"], r] = ours.get((a["centre_id"], r), 0) + n
                if actual[a["shipment_id"]] == "completed":
                    delivered[a["destination_id"], r] = delivered.get((a["destination_id"], r), 0) + n
        for c in snap.centres:                              # stock this plan already holds plus what is free now
            c.stock = {r: max(0, ours.get((c.centre_id, r), 0) + int(st["inventory"][c.centre_id][r]["available"] - st["inventory"][c.centre_id][r]["pending_loss"])) for r in PLAN_RESOURCES}
            c.reserved, c.incoming = {}, {}
            c.emergency_reserve = {r: min(n, free(st["inventory"][c.centre_id][r])) for r, n in c.emergency_reserve.items()}
        basis = self._basis(st)
        for d in snap.destinations:
            if d.kind == "shelter" and parent.get("demand_source") != "forecast_only":
                d.need = {r: max(0, basis[f"{d.destination_id}|{r}"] + delivered.get((d.destination_id, r), 0)) for r in PLAN_RESOURCES}
                d.verified_request = dict(d.need)
        status = {v["volunteer_id"]: v["status"] for v in st["volunteers"]}
        gone = {c.volunteer_id for c in old.crews if status.get(c.volunteer_id) != "available"}
        for v in snap.volunteers:
            if v.volunteer_id in gone:
                v.status = "cancelled"
        snap.seal()
        stage("replanning", 25)
        day, rest = divmod(int(now_min), 1440)
        event = {**q["event"], "at": f"D{day + 1} {rest // 60:02d}:{rest % 60:02d}"}
        new, ch = self.ai.reoptimise(old, event, snapshot=snap, actual={k: v for k, v in actual.items()}, void=void, cancelled=gone, release_late=clock == "real_time", tag=job["job_id"][-4:])
        stage("comparing", 85)
        kinds, caps = {d.destination_id: d.kind for d in new.snapshot.destinations}, {c.volunteer_id: c.capacity for c in new.crews}
        nw = {a["shipment_id"]: {k: a[k] for k in KEEP} | {"destination_kind": kinds[a["destination_id"]], "capacity": caps[a["volunteer_id"]]} for a in new.assignments}
        pend = {k: a for k, a in live.items() if a["status"] in ("available", "claimed")}
        cancel = [{"shipment_id": k, "centre_id": a["centre_id"], "destination_id": a["destination_id"], "items": a["items"], "status": a["status"], "volunteer_id": a.get("volunteer_id")} for k, a in sorted(pend.items()) if k not in nw]
        modify = [nw[k] | {"was": {"volunteer_id": a["planned_volunteer_id"], "pickup_min": a["pickup_min"], "delivery_min": a["delivery_min"], "status": a["status"]}} for k, a in sorted(pend.items())
                  if k in nw and (nw[k]["volunteer_id"], nw[k]["pickup_min"], nw[k]["delivery_min"]) != (a["planned_volunteer_id"], a["pickup_min"], a["delivery_min"])]
        fresh = [a for k, a in sorted(nw.items()) if k not in live]
        n_keep = len(pend) - len(cancel) - len(modify)
        pid = job["job_id"].replace("JOB", "PLN", 1)
        a_, b_ = parent["summary"], _pick(new.metrics)
        counts = {"new": len(fresh), "cancelled": len(cancel), "modified": len(modify), "unchanged": n_keep, "completed_preserved": sum(v == "completed" for v in actual.values()),
                  "in_transit_preserved": sum(v == "in_transit" for v in actual.values())}
        text = (f"{q['reason']} {counts['completed_preserved']} completed and {counts['in_transit_preserved']} in-transit deliveries stay untouched. "
                f"{n_keep} open deliveries are unchanged, {len(modify)} change volunteer or time, {len(cancel)} are cancelled and {len(fresh)} are new. "
                f"Unmet need {a_['total_unmet']:.0f} → {b_['total_unmet']:.0f} items; planned distance {a_['road_km']:.0f} → {b_['road_km']:.0f} km. Nothing changes until a coordinator approves.")
        comparison = {"parent": a_, "selected": b_, "counts": counts, "new": fresh, "cancelled": cancel, "modified": modify, "coverage_change": round(b_["coverage"] - a_["coverage"], 4),
                      "road_km_change": round(b_["road_km"] - a_["road_km"], 2), "remaining_unmet": b_["unmet_by_resource"], "requires_confirmation": ch["requires_confirmation"], "event": event,
                      "clock": clock, "explanation": text, "note": "Need may differ between the two plans, so coverage is measured against each plan's own need."}
        changes = {"new": fresh, "cancel": cancel, "modify": modify, "destinations": root["destinations"],
                   "basis": {"outstanding": {k: v + delivered.get(tuple(k.split("|")), 0) for k, v in basis.items()}, "delivered": {f"{d}|{r}": n for (d, r), n in delivered.items()}, "read_at": iso()}}
        stage("saving", 92)
        if not (fresh or cancel or modify):
            return {"plan_id": None, "outcome": "no_better_plan_found", "explanation": text}
        self._retire(q["root_id"], pid)
        return self._save(job, pid, "reallocation", q["root_id"], parent["version"] + 1, new, changes, None, comparison, parent_plan_id=parent["plan_id"], hypothetical=parent.get("hypothetical", False) or event["type"] == "demand_surge",
                          demand_source=parent.get("demand_source"), reason=q["reason"], counts=counts)

    def _retire(self, root_id: str, keep: str) -> None:
        """Only the newest proposal per plan stays open."""
        for p in list(self.s.query_all("PLAN#reallocation", "pending_approval#", index="g2")):
            if p["root_id"] == root_id and p["plan_id"] != keep:
                tx = Tx(self.s)
                self.plans._status(tx, p, "superseded", ("pending_approval",), superseded_by=keep)
                audit(tx, system(), "plan", p["plan_id"], "superseded", {"by": keep})
                try:
                    tx.commit()
                except Conflict:
                    pass


