"""Local worker process: outbox dispatcher, job queue and sweeper in one loop. AWS uses workers/aws.py instead."""
from __future__ import annotations

import logging
import time

from ..container import App

log = logging.getLogger("wintergrid.worker")


def tick(app: App, run_jobs: bool = True) -> dict:
    """One pass. Durable: everything is read from the datastore, so a restart loses nothing."""
    out = app.outbox.drain()
    ran = 0
    if run_jobs:
        for jid in [j["job_id"] for j in app.store.query_all("JOB#queued", index="g2")] + app.jobs.lost():
            try:
                log.info("job %s: %s", jid, app.jobs.run(jid))
            except Exception:
                log.warning("job %s will be retried", jid)
            ran += 1
            app.outbox.drain()
    return {**out, "jobs": ran, "sweep": app.reservations.sweep(), "recovered": app.plans.recover(),
            "losses_settled": app.settle_losses()}


def settle(app: App, rounds: int = 20) -> None:
    """Run until nothing is left to do (tests and scripts)."""
    for _ in range(rounds):
        r = tick(app)
        if not (r["published"] or r["jobs"]):
            return


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    app = App()
    log.info("local worker ready")
    while True:
        try:
            r = tick(app)
            if not (r["published"] or r["jobs"]):
                time.sleep(0.5)
        except KeyboardInterrupt:
            return
        except Exception:
            log.exception("worker pass failed")
            time.sleep(2)


if __name__ == "__main__":
    main()
