"""Lambda entry points. Each is a thin shell around the code that also runs locally."""
from __future__ import annotations

import json
import logging
from functools import lru_cache

from ..container import App
from ..repositories.store import from_item

log = logging.getLogger("wintergrid")
log.setLevel(logging.INFO)


@lru_cache(1)
def app() -> App:
    return App()


def publisher(event, context):
    """DynamoDB stream (new OUTBOX items only) → EventBridge. Failures stay pending and the sweeper retries them."""
    for r in event["Records"]:
        app().outbox.publish(from_item(_typed(r["dynamodb"]["NewImage"])))


def _typed(image: dict) -> dict:
    """Stream records of DynamoDB Local write an empty map as {} without its type, which boto3 refuses. Not seen documented for AWS; harmless there."""
    fix = lambda v: {"M": {}} if not v else {"M": _typed(v["M"])} if "M" in v else {"L": [fix(x) for x in v["L"]]} if "L" in v else v  # noqa: E731
    return {k: fix(v) for k, v in image.items()}


def _records(event, fn) -> dict:
    """Partial batch response: only failed messages return to the queue, and to the DLQ after the retry limit."""
    failed = []
    for r in event["Records"]:
        try:
            fn(json.loads(r["body"])["detail"])
        except Exception:
            log.exception("message %s failed", r["messageId"])
            failed.append({"itemIdentifier": r["messageId"]})
    return {"batchItemFailures": failed}


def events(event, context):
    return _records(event, app().handlers.handle)


def jobs(event, context):
    return _records(event, lambda ev: app().jobs.run(ev["entities"]["job_id"]))


def sweeper(event, context):
    a = app()
    for jid in a.jobs.lost():
        try:
            a.jobs.run(jid) if a.jobs.get(jid)["attempts"] >= a.cfg.job_max_attempts else _requeue(a, jid)
        except Exception:
            log.exception("job %s recovery failed", jid)
    out = {"sweep": a.reservations.sweep(), "recovered": a.plans.recover(), "losses_settled": a.settle_losses(), "outbox": a.outbox.drain()}
    log.info(json.dumps(out))
    return out


def _requeue(a: App, jid: str) -> None:
    """Send the run message again; the job lease decides who executes it."""
    from ..services.core import iso
    j = a.jobs.get(jid)
    a.outbox.send({"event_id": f"rerun-{jid}-{j['attempts']}", "event_type": "OptimizationRequested", "timestamp": iso(), "schema_version": "1.0", "entities": {"job_id": jid},
                   "data": {"kind": j["kind"]}, "versions": {}, "correlation_id": j.get("correlation_id") or jid, "actor": "system"})
