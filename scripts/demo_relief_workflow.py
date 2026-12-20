"""End-to-end relief operation through the HTTP API, with a separate worker process and DynamoDB Local.

    python scripts/demo_relief_workflow.py            # about 2 minutes
    python scripts/demo_relief_workflow.py --fast     # skips the four baselines

All data is synthetic and the cold wave is hypothetical. Nothing contacts AWS and no message leaves this computer.
Writes data/processed/backend/relief_workflow.json and measures API latency with --latency.
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import local_stack as L

COLD = {"id": "severe-cold-wave", "temperature_delta_c": -6, "duration_days": 3}


def main(q) -> dict:
    import httpx
    log: dict = {"environment": "local: DynamoDB Local, local worker, development sign-in", "data_status": "simulation_based", "steps": [], "checks": {}}
    with L.Stack(env="test", WINTERGRID_RATE_PER_MINUTE="0", WINTERGRID_BLOB_DIR=str(L.ROOT / ".local/demo-blobs")) as s:
        http, tok = httpx.Client(base_url=s.url, timeout=120), {}

        def api(user, method, path, expect=(200, 201, 202), key=None, **body):
            if user not in tok:
                tok[user] = http.post("/dev/token", json={"user": user}).raise_for_status().json()["access_token"]
            r = http.request(method, path, headers={"Authorization": f"Bearer {tok[user]}"} | ({"Idempotency-Key": key} if key else {}), json=body or None)
            if expect and r.status_code not in expect:
                raise SystemExit(f"{method} {path} → {r.status_code} {r.text[:600]}")
            return r.json() if expect else r

        def say(title, text, **data):
            log["steps"].append({"step": title, "summary": text, **data})
            print(f"\n{len(log['steps']):2d}. {title}\n    {text}")

        def check(name, ok):
            log["checks"][name] = bool(ok)
            print(f"    {'PASS' if ok else 'FAIL'}  {name}")

        def until(fn, what, seconds=600):
            end = time.time() + seconds
            while time.time() < end:
                if v := fn():
                    return v
                time.sleep(0.4)
            raise SystemExit(f"timed out waiting for {what}")

        C, C2 = "dev-coordinator-1", "dev-coordinator-2"
        ov = api(C, "GET", "/overview")
        say("Seeded city", f"{len(ov['zones'])} zones, {len(ov['centres'])} centres, {len(ov['shelters'])} shelters; synthetic data.")
        start = {(c["centre_id"], r): i["available"] for c in ov["centres"] for r, i in c["inventory"].items()}

        sc = api(C, "POST", "/scenarios", scenario=COLD)["forecast"]["summary"]
        b, n = (sum(v[k] for a, v in sc["city_demand"].items() if a.endswith("|72h") and not a.startswith("shelter")) for k in ("baseline", "scenario"))
        say("Hypothetical severe cold wave (-6 °C, 3 days)", f"City demand for goods on day 3 rises from {b:,.0f} to {n:,.0f} items.", city_demand=sc["city_demand"])
        say("Shortages", f"Unmet demand by day 3 rises from {sc['unmet_central_72h_baseline']:,.0f} to {sc['unmet_central_72h_scenario']:,.0f} units (centre stock within 5 km of each zone).")

        job = api(C, "POST", "/optimization/jobs", key="demo-relief-plan-1", horizon=72, strategy="balanced", scenario=COLD, include_baselines=not q.fast)
        again = api(C, "POST", "/optimization/jobs", key="demo-relief-plan-1", horizon=72, strategy="balanced", scenario=COLD, include_baselines=not q.fast)
        check("submitting the job twice creates one job", again["job_id"] == job["job_id"])

        def finished(jid):
            j = api(C, "GET", f"/optimization/jobs/{jid}")
            if j["status"] in ("failed", "cancelled"):
                raise SystemExit(f"job {jid} {j['status']}: {j.get('error')}")
            return j if j["status"] == "completed" else None
        j = until(lambda: finished(job["job_id"]), "the optimisation")
        pid = j["result"]["plan_id"]
        p = api(C, "GET", f"/plans/{pid}")
        m = p["summary"]
        say("Optimisation job", f"Completed in {j['seconds']} s: {m['assignments']} loads cover {m['coverage']:.0%} of need; {m['total_unmet']:,.0f} items cannot be supplied.", seconds=j["seconds"], summary=m)
        cmp_ = api(C, "GET", f"/plans/{pid}/comparison")
        rows = {"optimised": cmp_["selected"], **cmp_["baselines"]}
        say("Comparison with simple rules", "coverage / lowest zone / critical zone-resource pairs\n" + "\n".join(
            f"      {k:22s} {v['coverage']:6.1%} {v['min_zone_coverage']:6.1%} {v['critical_zone_resource_pairs']:4d}" for k, v in rows.items()), table=rows)
        now_ = {(c["centre_id"], r): i["available"] for c in api(C, "GET", "/overview")["centres"] for r, i in c["inventory"].items()}
        check("simulation and proposal consumed no stock", now_ == start)

        r = api(C, "POST", f"/plans/{pid}/approve", expect=None)
        check("a hypothetical plan cannot be approved by accident", r.status_code == 409 and r.json()["error"]["code"] == "HYPOTHETICAL_PLAN")
        a = api(C, "POST", f"/plans/{pid}/approve", acknowledge_hypothetical=True, note="Exercise")
        inv = {(c["centre_id"], r): i for c in api(C, "GET", "/overview")["centres"] for r, i in c["inventory"].items()}
        say("Approval", f"Plan is {a['status']}; stock reserved in {a['batches']} atomic batches: {sum(i['reserved'] for i in inv.values()):,} items.")
        check("reserved stock equals the plan", sum(i["reserved"] for i in inv.values()) == m["total_delivered"])

        pool, cur = [], None
        while True:
            pg = api(C, "GET", "/assignments/available?limit=100" + (f"&cursor={cur}" if cur else ""))
            pool, cur = pool + pg["items"], pg["next_cursor"]
            if not cur:
                break
        check("every load is open for claiming", len(pool) == m["assignments"])
        load = max((x for x in pool if x["destination_kind"] == "shelter" and x["load_units"] <= 40), key=lambda x: sum(x["items"].values()))
        aid, best = load["assignment_id"], load["planned_volunteer_id"]
        others = [f"V{i:03d}" for i in range(1, 60)]
        rivals = [v for v in others if v != best and (x := s.app.store.get(f"VOLUNTEER#{v}")) and x["status"] == "available" and x["vehicle_capacity_units"] >= load["load_units"]][:4]
        crowd = [f"dev-volunteer-{v}" for v in [best, *rivals]]
        for u in crowd:
            api(u, "GET", "/auth/me")
        with ThreadPoolExecutor(len(crowd)) as ex:
            rs = list(ex.map(lambda u: api(u, "POST", f"/assignments/{aid}/claim", expect=None), crowd))
        w = [u for u, x in zip(crowd, rs) if x.status_code == 200]
        say("Conflicting claims", f"{len(crowd)} volunteers claim {aid} at once → {[x.status_code for x in rs]}")
        check("exactly one volunteer gets the delivery", len(w) == 1 and sorted(x.status_code for x in rs)[1:] == [409] * (len(crowd) - 1))
        w = w[0]
        check("volunteers never see confirmation codes", "pickup_code" not in rs[crowd.index(w)].json())

        ops, mgr = f"dev-operator-{load['centre_id']}", f"dev-shelter-{load['destination_id']}"
        r = api(w, "POST", f"/assignments/{aid}/deliver", expect=None)
        check("delivery before pickup is refused", r.status_code == 409)
        code = next(x for x in api(ops, "GET", f"/centres/{load['centre_id']}/assignments")["items"] if x["assignment_id"] == aid)["pickup_code"]
        api(w, "POST", f"/assignments/{aid}/pickup", confirmation_code=code)
        api(w, "POST", f"/assignments/{aid}/depart")
        say("Pickup", f"{load['centre_id']} hands over {load['items']} with a six-digit code; the load is in transit.")

        sh = next(x for x in api(C, "GET", "/overview")["shelters"] if x["shelter_id"] != load["destination_id"] and sum(y["items"].get("blankets", 0) for y in pool if y["destination_id"] == x["shelter_id"]) >= 30)
        sm = f"dev-shelter-{sh['shelter_id']}"
        req = next(x for x in api(sm, "GET", f"/shelters/{sh['shelter_id']}")["requests"] if x["resource"] == "blankets")
        got = max(25, int(req["outstanding_quantity"] * 0.8))
        api(sm, "PATCH", f"/requests/{req['request_id']}", expected_version=req["version"], received_elsewhere=got)
        say("Requirement changes", f"{sh['shelter_id']} received {got} blankets from a local donor; outstanding falls from {req['outstanding_quantity']} to {req['outstanding_quantity'] - got}.")
        t = time.time()
        prop = until(lambda: next(iter(api(C, "GET", "/reallocation/proposals")["items"]), None), "a reallocation proposal")
        d = api(C, "GET", f"/reallocation/proposals/{prop['plan_id']}")
        say("Reallocation proposal", d["changes"]["explanation"], seconds_after_change=round(time.time() - t, 1), counts=d["changes"]["counts"])
        check("the in-transit delivery is preserved", d["changes"]["counts"]["in_transit_preserved"] == 1)
        check("nothing was redirected without approval", api(C, "GET", f"/plans/{pid}")["status"] == "approved")
        ap = api(C2, "POST", f"/reallocation/proposals/{prop['plan_id']}/approve", acknowledge_hypothetical=True)
        say("Revised plan approved", f"Version {ap['version']} is {ap['status']}; version 1 is {api(C, 'GET', f'/plans/{pid}')['status']}.")

        before = {x["resource"]: x["outstanding_quantity"] for x in api(mgr, "GET", f"/shelters/{load['destination_id']}")["requests"]}
        api(mgr, "POST", f"/assignments/{aid}/deliver")
        api(mgr, "POST", f"/assignments/{aid}/deliver")
        after = {x["resource"]: x["outstanding_quantity"] for x in api(mgr, "GET", f"/shelters/{load['destination_id']}")["requests"]}
        say("Delivery confirmed twice by the shelter", f"{load['destination_id']} outstanding {before} → {after}")
        check("the delivery counts once", all(before[r_] - after[r_] == min(n_, before[r_]) for r_, n_ in load["items"].items() if r_ in before))
        r = api(w, "POST", f"/assignments/{aid}/cancel", expect=None)
        check("a delivered load cannot be changed", r.status_code == 409)

        time.sleep(2)
        tot = {k: 0 for k in ("available", "reserved", "in_transit", "delivered", "unavailable", "written_off", "received_total")}
        for c in ov["centres"]:
            for i in api(C, "GET", f"/centres/{c['centre_id']}/inventory")["items"]:
                assert i["conserved"], i
                for k in tot:
                    tot[k] += i[k]
        say("Final inventory", json.dumps(tot), totals=tot)
        check("every unit is accounted for", tot["received_total"] == sum(start.values()) == sum(v for k, v in tot.items() if k != "received_total"))
        check("delivered stock equals the one delivery", tot["delivered"] == sum(load["items"].values()))
        au = api(C, "GET", f"/audit?entity=assignment&entity_id={aid}")["items"]
        no = api(C, "GET", "/notifications?limit=100")["items"]
        say("Audit trail of the delivery", " → ".join(f"{x['action']} ({x['role']})" for x in reversed(au)), audit=au)
        say("Coordinator notifications", "\n".join(f"      {x['type']:24s} {x['title']}" for x in reversed(no)).lstrip(), notifications=[x["type"] for x in no])
        check("the proposal and the delivery were notified", {"reallocation_proposed", "delivery_status"} <= {x["type"] for x in no})
        check("no event is stuck", not s.app.store.query("OUTBOX#dead", index="g2")[0])

        if q.latency:
            lat = {}
            for path in ("/auth/me", "/zones", "/vulnerability/map", "/forecasts?horizon=24", "/shortages", "/overview", "/centres/DC01/inventory", "/assignments/available", f"/plans/{pid}", f"/plans/{pid}/routes", "/notifications"):
                ms = []
                for _ in range(40):
                    t0 = time.perf_counter()
                    x = api(C, "GET", path, expect=None)
                    assert x.status_code == 200, (path, x.text[:200])
                    ms.append((time.perf_counter() - t0) * 1000)
                ms.sort()
                lat[path.replace(pid, "{id}")] = {"p50_ms": round(statistics.median(ms), 1), "p95_ms": round(ms[37], 1), "kb": round(len(x.content) / 1024, 1)}
            log["latency"] = lat
            print("\n    Latency on this computer, one client (not AWS):")
            for k, v in lat.items():
                print(f"      {k:28s} p50 {v['p50_ms']:7.1f} ms   p95 {v['p95_ms']:7.1f} ms   {v['kb']:8.1f} KB")
    log["passed"] = all(log["checks"].values())
    return log


if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--fast", action="store_true")
    a.add_argument("--latency", action="store_true")
    a.add_argument("--json", default=str(L.ROOT / "data/processed/backend/relief_workflow.json"))
    q = a.parse_args()
    r = main(q)
    Path(q.json).parent.mkdir(parents=True, exist_ok=True)
    Path(q.json).write_text(json.dumps(r, indent=1))
    print(f"\n{'ALL CHECKS PASSED' if r['passed'] else 'SOME CHECKS FAILED'} ({sum(r['checks'].values())}/{len(r['checks'])}). Details: {q.json}")
    raise SystemExit(not r["passed"])
