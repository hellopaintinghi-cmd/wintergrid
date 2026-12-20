"""Optimisation jobs, plans and reallocation. Coordinators only: people approve, the optimiser proposes."""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter

from ..dependencies import A, Coordinator, Cursor, Limit, OptKey
from ..errors import Conflict, NotFound
from ..schemas import models as M
from ..services.core import clean
from .operations import page

r = APIRouter(tags=["planning"])
PlanStatus = Literal["pending_approval", "reserving", "approved", "compensating", "failed", "rejected", "superseded", "completed"]
HIDE = ("blob_prefix", "changes_key", "rev")


def view(p: dict) -> dict:
    return clean(p, *HIDE)


@r.post("/optimization/jobs", response_model=M.JobOut, status_code=202)
def create_job(body: M.OptimizationIn, app: A, ctx: Coordinator, key: OptKey = None):
    """Returns at once. Poll the job; its result holds the plan id."""
    q = body.model_dump(exclude={"scenario"}) | ({"scenario": body.scenario.engine()} if body.scenario else {})
    return app.jobs.submit(ctx, "optimization", q, key, correlation_id=ctx.correlation_id)[0]


@r.get("/optimization/jobs", response_model=M.Page[M.JobOut])
def my_jobs(app: A, ctx: Coordinator, scope: Literal["mine", "all"] = "mine", limit: Limit = 20, cursor: Cursor = None):
    """`scope=all` also shows jobs of other coordinators and automatic plan revisions (newest first, one page)."""
    if scope == "all":
        rows = [j for st in ("queued", "running", "completed", "failed", "cancelled") for j in app.store.query(f"JOB#{st}", index="g2", limit=limit, forward=False)[0]]
        return page([clean(j) for j in sorted(rows, key=lambda j: j["created_at"], reverse=True)[:limit]])
    items, cur = app.store.query(f"JOB#BY#{ctx.sub}", index="g1", limit=limit, cursor=cursor, forward=False)
    return page([clean(i) for i in items], cur)


@r.get("/optimization/jobs/{job_id}", response_model=M.JobOut)
def job(job_id: str, app: A, ctx: Coordinator):
    """Also returns reallocation jobs."""
    return clean(app.jobs.get(job_id))


@r.post("/optimization/jobs/{job_id}/cancel", response_model=M.JobOut)
def cancel_job(job_id: str, app: A, ctx: Coordinator):
    return app.jobs.cancel(ctx, job_id)


@r.get("/plans", response_model=M.Page[M.PlanOut])
def plans(app: A, ctx: Coordinator, kind: Literal["optimization", "reallocation"] = "optimization", status: Optional[PlanStatus] = None, mine: bool = False, limit: Limit = 20, cursor: Cursor = None):
    pk, idx = (f"PLAN#BY#{ctx.sub}", "g1") if mine else (f"PLAN#{kind}", "g2")
    items, cur = app.store.query(pk, status + "#" if status else "", index=idx, limit=limit, cursor=cursor, forward=False)
    return page([view(p) for p in items if p["kind"] == kind or mine], cur)


@r.get("/plans/{plan_id}", response_model=M.PlanOut)
def plan(plan_id: str, app: A, ctx: Coordinator):
    """Plan with its deliveries, unmet need and reasons. `live_status` is the current state once approved."""
    p = app.plans.get(plan_id)
    live = {a["shipment_id"]: a for a in app.state.assignments(p["root_id"]) if a["plan_id"] == plan_id or p["status"] == "approved"}
    rows = [{**d, "live_status": live.get(d["shipment_id"], {}).get("status"), "assignment_id": f"{p['root_id']}.{d['shipment_id']}"} for d in app.blobs.get(p["blob_prefix"] + "details.json")]
    return view(p) | {"assignments": rows, "unmet": app.blobs.get(p["blob_prefix"] + "unmet.json"), "stale_reasons": app.plans.staleness(p) if p["status"] == "pending_approval" else []}


@r.post("/plans/{plan_id}/approve", response_model=M.PlanOut, responses={409: {"model": M.ErrorOut, "description": "PLAN_STALE, HYPOTHETICAL_PLAN, PLAN_RESERVATION_FAILED or INVALID_TRANSITION"}})
def approve(plan_id: str, app: A, ctx: Coordinator, body: M.ApproveIn = M.ApproveIn()):
    """Checks that the plan is still current, then reserves ALL its stock. On any conflict everything is released and the plan fails."""
    if app.plans.get(plan_id)["kind"] != "optimization":
        raise Conflict("approve reallocations under /reallocation/proposals", code="WRONG_KIND")
    return view(app.plans.approve(ctx, plan_id, body.acknowledge_hypothetical, body.note))


@r.post("/plans/{plan_id}/reject", response_model=M.PlanOut)
def reject(plan_id: str, body: M.RejectIn, app: A, ctx: Coordinator):
    return view(app.plans.reject(ctx, plan_id, body.reason))


@r.get("/plans/{plan_id}/routes", response_model=M.GeoOut)
def routes(plan_id: str, app: A, ctx: Coordinator, layer: Literal["route_network", "optimized_coverage", "facilities"] = "route_network"):
    """GeoJSON of this plan only. On AWS a short-lived S3 link is returned because layers can exceed Lambda's response limit."""
    k = app.plans.get(plan_id)["blob_prefix"] + f"{layer}.json"
    u = app.blobs.url(k)
    return {"layer": layer, "url": u} if u else {"layer": layer, "geojson": app.blobs.get(k)}


@r.get("/plans/{plan_id}/comparison")
def comparison(plan_id: str, app: A, ctx: Coordinator) -> dict:
    """Optimised plan against four simple rules on the same snapshot (plans), or against its parent (reallocations)."""
    p = app.plans.get(plan_id)
    return {"plan_id": plan_id, "kind": p["kind"], "data_status": p["data_status"], **app.blobs.get(p["blob_prefix"] + "comparison.json")}


# ------------------------------------------------------------------------------------------------ reallocation
@r.post("/reallocation/jobs", response_model=M.Page[M.JobOut], status_code=202, tags=["reallocation"])
def reallocate(body: M.ReallocationIn, app: A, ctx: Coordinator, key: OptKey = None):
    roots = [x for x in app.state.active_roots() if body.plan_id in (None, x["plan_id"])]
    if not roots:
        raise NotFound("no matching active plan", code="NO_ACTIVE_PLAN")
    ev = {"type": body.trigger} | ({"osm_way_ids": body.osm_way_ids} if body.trigger == "road_closed" else {}) | ({"demand_factor": body.demand_factor} if body.trigger == "demand_surge" else {})
    return page([app.optimization.request_reallocation(ctx, x["root_id"], ev, body.reason, key=f"{key}-{i}" if key else None)[0] for i, x in enumerate(roots)])


@r.get("/reallocation/proposals", response_model=M.Page[M.PlanOut], tags=["reallocation"])
def proposals(app: A, ctx: Coordinator, status: PlanStatus = "pending_approval", limit: Limit = 20, cursor: Cursor = None):
    items, cur = app.store.query("PLAN#reallocation", status + "#", index="g2", limit=limit, cursor=cursor, forward=False)
    return page([view(p) for p in items], cur)


@r.get("/reallocation/proposals/{proposal_id}", response_model=M.PlanOut, tags=["reallocation"])
def proposal(proposal_id: str, app: A, ctx: Coordinator):
    """New, cancelled, modified and unchanged deliveries with coverage and distance changes."""
    p = _proposal(app, proposal_id)
    return view(p) | {"changes": app.blobs.get(p["blob_prefix"] + "comparison.json"), "stale_reasons": app.plans.staleness(p) if p["status"] == "pending_approval" else []}


@r.post("/reallocation/proposals/{proposal_id}/approve", response_model=M.PlanOut, tags=["reallocation"], responses={409: {"model": M.ErrorOut}})
def approve_proposal(proposal_id: str, app: A, ctx: Coordinator, body: M.ApproveIn = M.ApproveIn()):
    return view(app.plans.approve(ctx, _proposal(app, proposal_id)["plan_id"], body.acknowledge_hypothetical, body.note))


@r.post("/reallocation/proposals/{proposal_id}/reject", response_model=M.PlanOut, tags=["reallocation"])
def reject_proposal(proposal_id: str, body: M.RejectIn, app: A, ctx: Coordinator):
    return view(app.plans.reject(ctx, _proposal(app, proposal_id)["plan_id"], body.reason))


def _proposal(app, pid: str) -> dict:
    p = app.plans.get(pid)
    if p["kind"] != "reallocation":
        raise NotFound(f"unknown reallocation proposal {pid}")
    return p


