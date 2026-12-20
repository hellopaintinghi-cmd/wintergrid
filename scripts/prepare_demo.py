"""Prepares the guided demo on a running local backend: two real plans, calculated now and stored as proposals.

    python scripts/start_backend.py            # terminal 1 (add --fresh for a clean start)
    python scripts/prepare_demo.py             # terminal 2, about four minutes

On AWS: `python scripts/deploy_aws.py demo --authorize ACCOUNT_ID`. Nothing is approved or reserved. Running it again reuses plans that are still valid proposals.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request

SEVERE = {"temperature_delta_c": -6, "duration_days": 5, "wind_delta_kmh": 8}      # = preset "Severe cold wave" of the simulator


def main(url: str, token: str | None = None) -> int:
    """`token` is given for a deployment (deploy_aws.py demo); locally the development sign-in is used."""

    def api(method: str, path: str, body: dict | None = None) -> dict:
        h = {"Content-Type": "application/json"} | ({"Authorization": f"Bearer {token}"} if token else {})
        req = urllib.request.Request(f"{url}/api/v1{path}", json.dumps(body).encode() if body is not None else None, h, method=method)
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())

    try:
        token = token or api("POST", "/dev/token", {"user": "dev-coordinator-1"})["access_token"]
    except urllib.error.URLError as e:
        print(f"The local demo backend does not answer at {url} ({e}). Start it with: python scripts/start_backend.py")
        return 1
    waiting = [p for p in api("GET", "/plans?status=pending_approval&limit=100")["items"]]
    for name, hypothetical, extra in (("Plan for the current need", False, {}), ("Plan for a severe cold wave (simulation)", True, {"scenario": SEVERE})):
        ok = next((p for p in waiting if p["hypothetical"] == hypothetical and p["horizon_hours"] == 72 and not api("GET", f"/plans/{p['plan_id']}")["stale_reasons"]), None)
        if ok:
            print(f"{name}: {ok['plan_id']} is still valid")
            continue
        job = api("POST", "/optimization/jobs", {"horizon": 72, "strategy": "balanced", "include_baselines": True, **extra})
        print(f"{name}: calculating", end="", flush=True)
        while job["status"] in ("queued", "running"):
            time.sleep(3)
            print(".", end="", flush=True)
            job = api("GET", f"/optimization/jobs/{job['job_id']}")
        if job["status"] != "completed":
            print(f" {job['status']}: {job.get('error')}")
            return 1
        s = api("GET", f"/plans/{job['result']['plan_id']}")["summary"]
        print(f" done in {job['seconds']:.0f} s. {job['result']['plan_id']}: {s['coverage']:.1%} of need, worst zone {s['min_zone_coverage']:.1%}")
    print("Ready. Open the frontend, sign in as NGO coordinator and choose “Guided demo”.")
    return 0


if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--url", default="http://127.0.0.1:8000")
    sys.exit(main(a.parse_args().url.rstrip("/")))
