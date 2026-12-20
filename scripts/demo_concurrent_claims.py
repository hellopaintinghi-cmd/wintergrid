"""Concurrency demonstration on DynamoDB Local (real TransactWriteItems, real HTTP, parallel clients).

    python scripts/demo_concurrent_claims.py                 # story + stress tests
    python scripts/demo_concurrent_claims.py --json out.json

This shows LOCAL results. DynamoDB Local executes transactions one after another and never raises TransactionConflict, which
the real service does under contention; the retry for it is covered by a stubbed unit test, not by this script.
"""
from __future__ import annotations

import argparse
import json
import random
import statistics
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import local_stack as L


def main(q) -> dict:
    import httpx
    out: dict = {"environment": "DynamoDB Local (not AWS)", "checks": {}}
    with L.Stack(env="test", WINTERGRID_RATE_PER_MINUTE="0", WINTERGRID_BLOB_DIR=str(L.ROOT / ".local/demo-blobs")) as s:
        from backend.app.services.inventory import conserved
        http = httpx.Client(base_url=s.url, timeout=60, limits=httpx.Limits(max_connections=80))
        tok = {u: http.post("/dev/token", json={"user": u}).json()["access_token"] for u in ("dev-coordinator-1", "dev-coordinator-2", "dev-operator-DC01")}

        def call(user, method, path, key=None, **body):
            h = {"Authorization": f"Bearer {tok[user]}"} | ({"Idempotency-Key": key} if key else {})
            return http.request(method, path, headers=h, json=body or None)

        def ledger():
            return s.app.store.get("CENTRE#DC01", "INV#blankets")

        def reset(n):                                     # bring DC01 to exactly n free blankets through the ledger API
            d = n - ledger()["available"]
            if d:
                r = call("dev-operator-DC01", "PATCH", "/centres/DC01/inventory", resource="blankets", action="count_up" if d > 0 else "count_down", quantity=abs(d), reason="demo stock count")
                assert r.status_code == 200, r.text

        def check(name, ok):
            out["checks"][name] = bool(ok)
            print(f"  {'PASS' if ok else 'FAIL'}  {name}")

        def parallel(jobs):
            gate = threading.Barrier(len(jobs))

            def go(j):
                gate.wait()
                t = time.perf_counter()
                r = call(*j[0], **j[1])
                return r, (time.perf_counter() - t) * 1000
            with ThreadPoolExecutor(len(jobs)) as ex:
                return list(ex.map(go, jobs))

        print("\n1. DC01 has 100 blankets. Two coordinators reserve 70 and 50 at the same moment.")
        reset(100)
        base = ledger()["reserved"]
        a = (("dev-coordinator-1", "POST", "/reservations", "demo-claim-70"), {"centre_id": "DC01", "items": {"blankets": 70}})
        b = (("dev-coordinator-2", "POST", "/reservations", "demo-claim-50"), {"centre_id": "DC01", "items": {"blankets": 50}})
        res = [r for r, _ in parallel([a, b])]
        for who, r in zip((70, 50), res):
            print(f"     {who} blankets → HTTP {r.status_code} {r.json().get('reservation_id') or r.json()['error']['code']}")
        won = [n for n, r in zip((70, 50), res) if r.status_code == 201]
        i = ledger()
        out["story"] = {"won": won, "statuses": [r.status_code for r in res], "available": i["available"], "reserved": i["reserved"] - base}
        check("exactly one request succeeds, the other gets HTTP 409", sorted(r.status_code for r in res) == [201, 409])
        check("stock is never overbooked", i["available"] == 100 - won[0] and i["reserved"] - base == won[0])

        print("2. The winner's request is sent 20 more times with the same Idempotency-Key.")
        win = a if won == [70] else b
        rep = [r for r, _ in parallel([win] * 20)]
        rid = (res[0] if won == [70] else res[1]).json()["reservation_id"]
        check("every duplicate returns the original reservation (HTTP 200)", all(r.status_code == 200 and r.json()["reservation_id"] == rid and r.json()["replayed"] for r in rep))
        check("duplicates consume nothing", ledger()["available"] == i["available"])
        bad = call(win[0][0], "POST", "/reservations", win[0][3], centre_id="DC01", items={"blankets": 1})
        check("reusing a key for a different request is refused", bad.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED")

        print("3. The reservation is cancelled 10 times in parallel.")
        can = [r for r, _ in parallel([((win[0][0], "POST", f"/reservations/{rid}/cancel"), {})] * 10)]
        j = ledger()
        check("stock is released exactly once", all(r.status_code == 200 for r in can) and j["available"] == 100 and j["reserved"] == base)
        check("the ledger is conserved", conserved(j))
        out["final_inventory"] = {k: j[k] for k in ("available", "reserved", "in_transit", "delivered", "unavailable", "written_off", "received_total")}

        print(f"4. Stress: {q.requests} requests of random size, {q.workers} at a time, for 1,000 blankets; every fourth is sent twice.")
        reset(1000)
        base, rng = ledger()["reserved"], random.Random(7)
        jobs = [(("dev-coordinator-1", "POST", "/reservations", f"stress-key-{k:05d}"), {"centre_id": "DC01", "items": {"blankets": rng.randint(1, 25)}}) for k in range(q.requests)]
        jobs += jobs[::4]
        rng.shuffle(jobs)

        def timed(j):
            t = time.perf_counter()
            r = call(*j[0], **j[1])
            return r.status_code, r.json(), (time.perf_counter() - t) * 1000
        t = time.perf_counter()
        with ThreadPoolExecutor(q.workers) as ex:
            rs = list(ex.map(timed, jobs))
        sec = time.perf_counter() - t
        ok = {x["reservation_id"]: x["items"]["blankets"] for c, x, _ in rs if c in (200, 201)}
        i, ms = ledger(), sorted(m for *_, m in rs)
        codes = {str(c): sum(x[0] == c for x in rs) for c in sorted({x[0] for x in rs})}
        out["stress"] = {"requests": len(jobs), "parallel": q.workers, "status_codes": codes, "reservations": len(ok), "blankets_reserved": sum(ok.values()), "available_left": i["available"], "seconds": round(sec, 2),
                         "requests_per_second": round(len(jobs) / sec, 1), "latency_ms": {"p50": round(statistics.median(ms), 1), "p95": round(ms[int(0.95 * len(ms))], 1), "max": round(ms[-1], 1)}}
        print("     " + json.dumps(out["stress"]))
        check("stress: reserved stock equals the confirmed reservations", sum(ok.values()) == i["reserved"] - base)
        check("stress: available + reserved = 1,000 and nothing is negative", i["available"] + sum(ok.values()) == 1000 and i["available"] >= 0 and conserved(i))
        check("stress: no server errors", not [c for c in codes if c.startswith("5")])
    out["passed"] = all(out["checks"].values())
    return out


if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--requests", type=int, default=400)
    a.add_argument("--workers", type=int, default=40)
    a.add_argument("--json", default=str(L.ROOT / "data/processed/backend/concurrency_demo.json"))
    q = a.parse_args()
    r = main(q)
    Path(q.json).parent.mkdir(parents=True, exist_ok=True)
    Path(q.json).write_text(json.dumps(r, indent=1))
    print(f"\n{'ALL CHECKS PASSED' if r['passed'] else 'SOME CHECKS FAILED'} (local emulator, not AWS). Details: {q.json}")
    raise SystemExit(not r["passed"])
