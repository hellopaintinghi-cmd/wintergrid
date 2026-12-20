"""Persistent background jobs: create → queue → run with a lease → save results.

Messages may arrive more than once. A conditional lease lets one worker run a job; duplicates return at once.
A worker that dies loses its lease, and the job is retried up to a limit.
"""
from __future__ import annotations

import logging
import time
from datetime import timedelta

from ..errors import Conflict, DomainError, InvalidTransition, NotFound
from ..repositories.store import Store, Tx
from .core import COORDINATOR, Ctx, audit, clean, emit, idempotent, iso, new_id, now, system

log = logging.getLogger("wintergrid.jobs")


class JobCancelled(Exception):
    pass


class Jobs:
    def __init__(self, store: Store, settings):
        self.s, self.cfg, self.runners = store, settings, {}

    def get(self, job_id: str) -> dict:
        j = self.s.get(f"JOB#{job_id}")
        if not j:
            raise NotFound(f"unknown job {job_id}")
        return j

    def add(self, tx: Tx, ctx: Ctx, kind: str, params: dict, job_id: str | None = None, **kw) -> dict:
        t, jid = iso(), job_id or new_id("JOB")
        j = {"pk": f"JOB#{jid}", "sk": "META", "g1pk": f"JOB#BY#{ctx.sub}", "g1sk": f"{t}#{jid}", "g2pk": "JOB#queued", "g2sk": f"{t}#{jid}", "job_id": jid, "kind": kind,
             "status": "queued", "stage": "queued", "progress": 0, "params": params, "attempts": 0, "max_attempts": self.cfg.job_max_attempts, "created_by": ctx.sub,
             "created_at": t, "updated_at": t, "stages": [], **kw}
        tx.put(j)
        audit(tx, ctx, "job", jid, "queued", {"kind": kind})
        emit(tx, ctx, "OptimizationRequested", {"job_id": jid}, {"kind": kind}, event_id=f"run-{jid}")
        return clean(j)

    def submit(self, ctx: Ctx, kind: str, params: dict, key: str | None, **kw) -> tuple[dict, bool]:
        ctx.need(COORDINATOR)
        return idempotent(self.s, ctx, f"job-{kind}", key, params, lambda tx: self.add(tx, ctx, kind, params, **kw))

    def cancel(self, ctx: Ctx, job_id: str) -> dict:
        ctx.need(COORDINATOR)
        j = self.get(job_id)
        if j["status"] == "cancelled":
            return clean(j)
        tx = Tx(self.s)
        if j["status"] == "running":                       # the solver cannot be interrupted; it stops at the next stage
            tx.update(j["pk"], set={"cancel_requested": True, "updated_at": iso()}, cond="#status = :r", vals={":r": "running"}, err=InvalidTransition("the job just finished"))
        else:
            tx.update(j["pk"], set={"status": "cancelled", "stage": "cancelled", "g2pk": "JOB#cancelled", "finished_at": iso(), "updated_at": iso()}, cond="#status = :q", vals={":q": "queued"},
                      err=InvalidTransition(f"a job that is {j['status']} cannot be cancelled"))
        audit(tx, ctx, "job", job_id, "cancel_requested")
        tx.commit()
        return clean(self.get(job_id))

    def stage(self, job_id: str, name: str, progress: int) -> None:
        """Progress heartbeat; extends the lease and honours cancellation."""
        j = self.get(job_id)
        if j.get("cancel_requested"):
            raise JobCancelled
        Tx(self.s).update(j["pk"], set={"stage": name, "progress": progress, "updated_at": iso(), "lease_until": iso(now() + timedelta(seconds=self.cfg.job_lease_s)),
                                        "stages": j["stages"] + [{"stage": name, "at": iso()}]}, cond="#status = :r AND #attempts = :n", vals={":r": "running", ":n": j["attempts"]}).commit()

    def run(self, job_id: str) -> str:
        """Process one queue message. Returns the outcome; raises only if the message should be redelivered."""
        j = self.get(job_id)
        if j["status"] in ("completed", "failed", "cancelled"):
            return f"already_{j['status']}"
        if j["status"] == "running" and j["lease_until"] > iso():
            return "already_running"
        if j["attempts"] >= j["max_attempts"]:
            self._end(j, "failed", error={"code": "ATTEMPTS_EXHAUSTED", "message": "the worker stopped repeatedly while running this job"})
            return "failed"
        n = j["attempts"] + 1
        try:
            Tx(self.s).update(j["pk"], set={"status": "running", "stage": "starting", "progress": 1, "attempts": n, "started_at": iso(), "updated_at": iso(), "g2pk": "JOB#running",
                                            "lease_until": iso(now() + timedelta(seconds=self.cfg.job_lease_s))}, cond="#attempts = :n AND #status IN (:q, :r)",
                              vals={":n": j["attempts"], ":q": "queued", ":r": "running"}).commit()
        except Conflict:
            return "already_running"                       # another worker won the lease
        j, t = self.get(job_id), time.perf_counter()
        try:
            result = self.runners[j["kind"]](j, lambda name, pct: self.stage(job_id, name, pct))
        except JobCancelled:
            self._end(j, "cancelled")
            return "cancelled"
        except DomainError as e:                           # bad input or a business conflict: retrying cannot help
            self._end(j, "failed", error={"code": e.code, "message": e.message})
            return "failed"
        except Exception as e:
            log.exception("job %s attempt %d failed", job_id, n)
            err = {"code": "WORKER_ERROR", "message": f"{type(e).__name__} while running stage '{self.get(job_id)['stage']}'"}
            if n >= j["max_attempts"]:
                self._end(j, "failed", error=err)
                return "failed"
            Tx(self.s).update(j["pk"], set={"status": "queued", "stage": "waiting_for_retry", "g2pk": "JOB#queued", "last_error": err, "updated_at": iso()}, cond="#attempts = :n", vals={":n": n}).commit()
            raise
        self._end(j, "completed", result=result, seconds=round(time.perf_counter() - t, 2))
        return "completed"

    def _end(self, j: dict, status: str, **kw) -> None:
        ctx, tx = system(j.get("correlation_id")), Tx(self.s)
        tx.update(j["pk"], set={"status": status, "stage": status, "progress": 100 if status == "completed" else None, "g2pk": f"JOB#{status}", "finished_at": iso(), "updated_at": iso(), **kw},
                  cond="#status IN (:q, :r) AND #attempts = :n", vals={":q": "queued", ":r": "running", ":n": j["attempts"]})
        audit(tx, ctx, "job", j["job_id"], status, {k: v for k, v in kw.items() if k != "result"})
        if status != "cancelled":
            emit(tx, ctx, "OptimizationCompleted" if status == "completed" else "OptimizationFailed", {"job_id": j["job_id"], **({"plan_id": kw["result"]["plan_id"]} if kw.get("result", {}).get("plan_id") else {})},
                 {"kind": j["kind"], "requested_by": j["created_by"], **({"explanation": kw["result"]["explanation"]} if kw.get("result", {}).get("explanation") else {}), **({"error": kw["error"]["message"]} if "error" in kw else {})}, event_id=f"ended-{j['job_id']}")
        tx.commit()

    def lost(self) -> list[str]:
        """Jobs whose worker died (lease over)."""
        return [j["job_id"] for j in self.s.query_all("JOB#running", index="g2") if j["lease_until"] <= iso()]
