"""Tests a running WinterGrid through its public API and writes the evidence to a JSON file.

    python scripts/verify_deployment.py --authorize ACCOUNT_ID               # the stack on AWS: sign-in, roles, concurrency, latency, cold starts
    python scripts/verify_deployment.py --authorize ACCOUNT_ID --workflow    # also the whole relief operation; changes the demonstration data, run `deploy_aws.py reset` afterwards
    python scripts/verify_deployment.py --local --workflow                   # the same checks against the local emulator (rehearsal, not AWS evidence)

On AWS it creates five temporary accounts with random passwords and removes them at the end. The concurrency test uses its own
stock record, which no map, plan or total includes. No message is sent to anyone.
"""
from __future__ import annotations

import json
import random
import re
import secrets
import statistics
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import deploy_aws as D

ROOT = D.ROOT
ROLES = {"coordinator": "coordinator", "centre_operator": "centre_operator", "shelter_manager": "shelter_manager", "volunteer_a": "volunteer", "volunteer_b": "volunteer"}


class LocalTarget:
    name, https = "local: DynamoDB Local, local worker, development sign-in (not AWS)", False

    def __init__(self):
        import local_stack as L
        self.stack = L.Stack(env="test", WINTERGRID_RATE_PER_MINUTE="0", WINTERGRID_BLOB_DIR=str(ROOT / ".local/verify-blobs"))

    def __enter__(self):
        self.stack.__enter__()
        self.url, self.tokens = self.stack.url, {}
        return self

    def __exit__(self, *e):
        self.stack.__exit__()

    def token(self, who: str, entity: str = "") -> str:
        import httpx
        u = {"coordinator": "dev-coordinator-1", "centre_operator": f"dev-operator-{entity or 'DC01'}", "shelter_manager": f"dev-shelter-{entity or 'SH01'}"}.get(who) or f"dev-volunteer-{entity or 'V002'}"
        if u not in self.tokens:
            self.tokens[u] = httpx.post(self.url + "/dev/token", json={"user": u}).raise_for_status().json()["access_token"]
        return self.tokens[u]


class AwsTarget:
    https = True

    def __init__(self, q):
        self.c = D.Cloud(q)
        self.c.authorize(q.authorize)
        self.o = self.c.outputs()
        self.url, self.origin = self.o["ApiUrl"], self.c.origin()
        self.name = f"AWS account stack {self.c.stack} in {self.c.region}"
        self.run, self.people, self.linked = secrets.token_hex(4), {}, {}

    def __enter__(self):
        try:
            for who, role in ROLES.items():
                email = f"verify-{self.run}-{who.replace('_', '-')}@demo.wintergrid.example"
                self.people[who] = {"email": email, "role": role}
                entity = {"centre_operator": "DC01", "shelter_manager": "SH01", "volunteer": "V002"}.get(role, "")
                self.people[who]["sub"], pw = self.c.add_user(email, role, entity, "Temporary verification account", self.o["UserPoolId"], self.o["TableName"])
                self.linked[who] = entity
                self.people[who] |= self.sign_in(email, pw)
        except BaseException:
            self.__exit__()
            raise
        return self

    def sign_in(self, email: str, pw: str) -> dict:
        return D.sign_in(self.o, email, pw)

    def __exit__(self, *e):
        idp, store = self.c.s.client("cognito-idp"), self.c.store(self.o["TableName"])
        for p in self.people.values():
            try:
                idp.admin_delete_user(UserPoolId=self.o["UserPoolId"], Username=p["email"])
            except idp.exceptions.UserNotFoundException:
                pass
            if "sub" in p:
                store.c.delete_item(TableName=store.table, Key={"pk": {"S": f"USER#{p['sub']}"}, "sk": {"S": "PROFILE"}})

    def token(self, who: str, entity: str = "") -> str:
        """The API reads the link to a centre, shelter or volunteer from the user record, so a temporary account can be moved."""
        if entity and self.linked[who] != entity:
            from backend.app.seed import user_item
            p = self.people[who]
            self.c.store(self.o["TableName"]).put_many([user_item(p["sub"], p["role"], entity, "Temporary verification account")])
            self.linked[who] = entity
        return self.people[who]["access"]

    def resource(self, logical: str) -> str:
        return self.c.s.client("cloudformation").describe_stack_resource(StackName=self.c.stack, LogicalResourceId=logical)["StackResourceDetail"]["PhysicalResourceId"]


class Run:
    def __init__(self, t):
        import httpx
        self.t, self.http = t, httpx.Client(base_url=t.url, timeout=60, limits=httpx.Limits(max_connections=60))
        self.out: dict = {"environment": t.name, "started": datetime.now(timezone.utc).isoformat(timespec="seconds"), "data_status": "synthetic demonstration data", "checks": {}, "steps": []}
        self.throttled = 0

    def raw(self, method: str, path: str, token: str | None = None, headers: dict | None = None, **kw):
        return self.http.request(method, path, headers=({"Authorization": f"Bearer {token}"} if token else {}) | (headers or {}), **kw)

    def api(self, who, method, path, body=None, key=None, expect: tuple | None = (200, 201, 202)):
        """`who` is a name or (name, entity). Throttled requests (429) and short 503 answers are repeated; every write sent here is idempotent."""
        tok = self.t.token(*((who,) if isinstance(who, str) else who))
        for n in range(8):
            r = self.raw(method, path, tok, {"Idempotency-Key": key} if key else None, json=body)
            if r.status_code not in (429, 503):
                break
            self.throttled += 1
            time.sleep(min(4, 0.2 * 2 ** n) * (0.5 + random.random()))
        if expect and r.status_code not in expect:
            raise SystemExit(f"{method} {path} → {r.status_code} {r.text[:500]}")
        return r.json() if expect else r

    def check(self, name: str, ok) -> None:
        self.out["checks"][name] = bool(ok)
        print(f"  {'PASS' if ok else 'FAIL'}  {name}", flush=True)

    def say(self, text: str, **data) -> None:
        self.out["steps"].append({"step": text, **data})
        print(f"\n{text}", flush=True)

    def parallel(self, calls: list[tuple]) -> list:
        gate = threading.Barrier(len(calls))

        def go(c):
            gate.wait()
            return self.api(*c[0], **c[1], expect=None)
        with ThreadPoolExecutor(len(calls)) as ex:
            return list(ex.map(go, calls))

    def until(self, fn, what: str, seconds: float, pause: float = 3):
        end = time.time() + seconds
        while time.time() < end:
            if v := fn():
                return v
            time.sleep(pause)
        raise SystemExit(f"timed out waiting for {what}")

    # ---------------------------------------------------------------------------------------------- access
    def access(self) -> None:
        self.say("1. Reachability and access control")
        t0 = time.perf_counter()
        r = self.raw("GET", "/health")
        self.out["first_request_ms"] = round((time.perf_counter() - t0) * 1000)
        self.check("health answers", r.status_code == 200 and r.json() == {"status": "ok"})
        self.check("the datastore is ready", self.raw("GET", "/ready").status_code == 200)
        self.check("no token is refused (401)", self.raw("GET", "/overview").status_code == 401)
        self.check("a wrong token is refused (401)", self.raw("GET", "/overview", "not.a.token").status_code == 401)
        tok = self.t.token("coordinator")
        h, p, s = tok.split(".")
        self.check("a token with a changed signature is refused (401)", self.raw("GET", "/overview", f"{h}.{p}.{s[:-6]}{'A' * 6 if s[-6:] != 'A' * 6 else 'B' * 6}").status_code == 401)
        for who, role in ROLES.items():
            self.check(f"{who} signs in with the role {role}", self.api(who, "GET", "/auth/me")["role"] == role)
        for who in ("centre_operator", "shelter_manager", "volunteer_a"):
            self.check(f"{who} cannot create a plan (403)", self.api(who, "POST", "/optimization/jobs", {"horizon": 24}, "verify-forbidden-1", expect=None).status_code == 403)
        op, mgr = ("centre_operator", "DC01"), ("shelter_manager", "SH01")
        self.check("an operator sees only the free stock of another centre", "reserved" not in self.api(op, "GET", "/centres/DC02/inventory")["items"][0] and "reserved" in self.api(op, "GET", "/centres/DC01/inventory")["items"][0])
        self.check("an operator cannot open the deliveries of another centre (403)", self.api(op, "GET", "/centres/DC02/assignments", expect=None).status_code == 403)
        self.check("a shelter manager cannot see the requests of another shelter", "requests" not in self.api(mgr, "GET", "/shelters/SH02") and "requests" in self.api(mgr, "GET", "/shelters/SH01"))
        self.check("a shelter manager cannot open the deliveries of another shelter (403)", self.api(mgr, "GET", "/shelters/SH02/deliveries", expect=None).status_code == 403)
        if self.t.https:
            self.check("the development sign-in does not exist", self.raw("POST", "/dev/token", tok, json={"user": "dev-coordinator-1"}).status_code == 404)
            self.check("an ID token is not accepted as access token (401)", self.raw("GET", "/auth/me", self.t.people["coordinator"]["id"]).status_code == 401)
            pre = lambda o: self.raw("OPTIONS", "/overview", None, {"Origin": o, "Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "authorization"}).headers.get("access-control-allow-origin")  # noqa: E731
            self.check("the website may call the API from the browser", self.t.origin and pre(self.t.origin) == self.t.origin)
            self.check("other websites may not", pre("https://example.com") is None)
            b = self.t.c.s.client("s3").get_public_access_block(Bucket=self.t.o["DocumentsBucket"])["PublicAccessBlockConfiguration"]
            self.check("the document bucket blocks all public access", all(b.values()))

    # ---------------------------------------------------------------------------------------------- concurrency
    def concurrency(self, requests: int, workers: int) -> None:
        C, k = "coordinator", secrets.token_hex(4)
        lab = self.api(C, "POST", "/demo/sandbox", {"blankets": 100})["centre_id"]
        stock = lambda cid=lab: self.api(C, "GET", f"/centres/{cid}/inventory")["items"][0]  # noqa: E731
        self.say(f"2. Two teams ask for 70 and 50 of 100 blankets at the same moment (temporary stock {lab})")
        ask = {n: ((C, "POST", "/reservations"), {"body": {"centre_id": lab, "items": {"blankets": n}}, "key": f"verify-{k}-{n}"}) for n in (70, 50)}
        res = dict(zip(ask, self.parallel(list(ask.values()))))
        for n, r in res.items():
            print(f"     {n} blankets → HTTP {r.status_code} {r.json().get('reservation_id') or r.json()['error']['code']}")
        won, i = [n for n, r in res.items() if r.status_code == 201], stock()
        self.out["claim"] = {"statuses": {str(n): r.status_code for n, r in res.items()}, "won": won, "available": i["available"], "reserved": i["reserved"]}
        self.check("exactly one request succeeds and the other is refused (409)", sorted(r.status_code for r in res.values()) == [201, 409])
        if len(won) != 1:
            raise SystemExit("the result of the claim is not the expected one; the remaining checks would be meaningless")
        self.check("nothing is overbooked", i["available"] == 100 - won[0] and i["reserved"] == won[0] and i["conserved"])
        rid = res[won[0]].json()["reservation_id"]
        rep = self.parallel([ask[won[0]]] * 20)
        self.check("20 repeats of the winning request return the same reservation", all(r.status_code == 200 and r.json()["reservation_id"] == rid for r in rep) and stock()["reserved"] == won[0])
        can = self.parallel([((C, "POST", f"/reservations/{rid}/cancel"), {})] * 10)
        i = stock()
        self.check("10 simultaneous cancellations release the stock once", all(r.status_code == 200 for r in can) and i["available"] == 100 and i["reserved"] == 0 and i["conserved"])
        au = [a["action"] for a in self.api(C, "GET", f"/audit?entity=reservation&entity_id={rid}")["items"]]
        self.out["claim"]["audit"] = au
        self.check("the audit trail has one creation and one cancellation", len(au) == 2 and len(set(au)) == 2)

        lab2, rng = self.api(C, "POST", "/demo/sandbox", {"blankets": 1000})["centre_id"], random.Random(7)
        self.say(f"3. {requests} requests of random size, {workers} at a time, for 1,000 blankets; every fourth is sent twice")
        jobs = [(n, rng.randint(1, 1 + 4000 // requests)) for n in range(requests)]
        jobs += jobs[::4]
        rng.shuffle(jobs)

        def one(j):
            t = time.perf_counter()
            r = self.api(C, "POST", "/reservations", {"centre_id": lab2, "items": {"blankets": j[1]}}, f"stress-{k}-{j[0]:05d}", expect=None)
            return r.status_code, r.json(), (time.perf_counter() - t) * 1000
        before, t = self.throttled, time.perf_counter()
        with ThreadPoolExecutor(workers) as ex:
            rs = list(ex.map(one, jobs))
        sec, i = time.perf_counter() - t, stock(lab2)
        ok = {x["reservation_id"]: x["items"]["blankets"] for s, x, _ in rs if s in (200, 201)}
        ms = sorted(m for *_, m in rs)
        self.out["stress"] = {"requests": len(jobs), "parallel": workers, "status_codes": {str(s): sum(x[0] == s for x in rs) for s in sorted({x[0] for x in rs})}, "reservations": len(ok), "blankets_reserved": sum(ok.values()),
                              "available_left": i["available"], "seconds": round(sec, 1), "throttled_and_repeated": self.throttled - before,
                              "latency_ms_including_repeats": {"p50": round(statistics.median(ms)), "p95": round(ms[int(0.95 * len(ms))]), "max": round(ms[-1])}}
        print("     " + json.dumps(self.out["stress"]))
        self.check("reserved stock equals the confirmed reservations", sum(ok.values()) == i["reserved"])
        self.check("reserved + available = 1,000 and nothing is negative", i["reserved"] + i["available"] == 1000 and i["available"] >= 0 and i["conserved"])
        self.check("no server errors", not any(x[0] >= 500 for x in rs))

        lab3 = self.api(C, "POST", "/demo/sandbox", {"blankets": 10})["centre_id"]
        self.api(C, "POST", "/reservations", {"centre_id": lab3, "items": {"blankets": 10}, "ttl_minutes": 1}, f"expire-{k}")
        self.say("4. A reservation that nobody uses expires after one minute")
        t = time.time()
        self.until(lambda: stock(lab3)["available"] == 10, "the expiry", 420, 5)
        self.out["expiry_seconds"] = round(time.time() - t)
        self.check("the stock came back by itself", stock(lab3)["conserved"])

    # ---------------------------------------------------------------------------------------------- latency
    def latency(self, repeats: int) -> None:
        self.say(f"5. Response times from this computer, one request at a time, {repeats} each")
        out = {}
        for path in ("/auth/me", "/zones", "/vulnerability/map", "/forecasts?horizon=72", "/shortages", "/overview", "/plans", "/copilot/briefing"):
            ms = []
            for _ in range(repeats):
                t = time.perf_counter()
                r = self.raw("GET", path, self.t.token("coordinator"))
                if r.status_code != 200:
                    raise SystemExit(f"{path} → {r.status_code} {r.text[:300]}")
                ms.append((time.perf_counter() - t) * 1000)
            out[path] = {"first_ms": round(ms[0]), "p50_ms": round(statistics.median(ms)), "max_ms": round(max(ms))}
            print(f"     {path:24s} first {out[path]['first_ms']:6d}   median {out[path]['p50_ms']:6d}   slowest {out[path]['max_ms']:6d} ms")
        self.out["latency"] = out
        self.check("every page request stays below the 30 s limit of API Gateway", all(v["max_ms"] < 29_000 for v in out.values()))

    # ---------------------------------------------------------------------------------------------- whole operation
    def geo(self, path: str) -> list:
        """Map layers are inline or behind a short-lived S3 link."""
        g = self.api("coordinator", "GET", path)
        if g.get("url"):
            import httpx
            g["geojson"] = httpx.get(g["url"], timeout=60).raise_for_status().json()
        return g["geojson"]["features"]

    def workflow(self) -> None:
        import pandas as pd
        C, k = "coordinator", secrets.token_hex(4)
        self.say("6. Relief operation from need to delivery")
        ov = self.api(C, "GET", "/overview")
        if self.api(C, "GET", "/plans?status=approved")["items"]:
            raise SystemExit("A plan is already approved. Run `deploy_aws.py reset` first, so the totals can be checked.")
        start = {(c["centre_id"], r): i["available"] for c in ov["centres"] for r, i in c["inventory"].items()}
        top = self.geo("/vulnerability/map")
        sc = self.api(C, "POST", "/scenarios", {"scenario": {"id": "verify", "temperature_delta_c": -6, "duration_days": 3}})["forecast"]["summary"]
        self.check("a cold wave raises the predicted shortage", sc["unmet_central_72h_scenario"] > sc["unmet_central_72h_baseline"])
        t, body = time.time(), {"horizon": 72, "strategy": "balanced", "include_baselines": True}
        job = self.api(C, "POST", "/optimization/jobs", body, f"verify-plan-{k}")
        self.check("submitting the job twice creates one job", self.api(C, "POST", "/optimization/jobs", body, f"verify-plan-{k}")["job_id"] == job["job_id"])

        def done():
            j = self.api(C, "GET", f"/optimization/jobs/{job['job_id']}")
            if j["status"] in ("failed", "cancelled"):
                raise SystemExit(f"the job {j['status']}: {j.get('error')}")
            return j if j["status"] == "completed" else None
        j = self.until(done, "the plan", 1800)
        pid = j["result"]["plan_id"]
        p, cmp_ = self.api(C, "GET", f"/plans/{pid}"), self.api(C, "GET", f"/plans/{pid}/comparison")
        m, rows = p["summary"], {"optimised": cmp_["selected"], **cmp_["baselines"]}
        self.out["plan"] = {"plan_id": pid, "job_seconds": j["seconds"], "wait_seconds": round(time.time() - t), "summary": m, "comparison": {n: {x: v[x] for x in ("coverage", "min_zone_coverage", "critical_zone_resource_pairs")} for n, v in rows.items()}}
        print(f"     {len(top)} zones ranked; the plan took {j['seconds']} s, covers {m['coverage']:.1%} and at least {m['min_zone_coverage']:.1%} in every zone; first come, first served reaches {min(v['min_zone_coverage'] for v in rows.values()):.1%} in the worst case")
        totals = lambda f: sum(i[f] for c in self.api(C, "GET", "/overview")["centres"] for i in c["inventory"].values())  # noqa: E731
        self.check("a proposal reserves nothing", totals("available") == sum(start.values()) and totals("reserved") == 0)
        self.check("routes are stored and readable", len(self.geo(f"/plans/{pid}/routes")) > 0)
        t = time.time()
        self.check("approval succeeds", self.api(C, "POST", f"/plans/{pid}/approve", {"note": "verification"})["status"] == "approved")
        self.out["approval_seconds"] = round(time.time() - t, 1)
        self.check("approval reserves exactly the planned items", totals("reserved") == m["total_delivered"])

        pool, cur = [], None
        while True:
            pg = self.api(C, "GET", "/assignments/available?limit=100" + (f"&cursor={cur}" if cur else ""))
            pool, cur = pool + pg["items"], pg["next_cursor"]
            if not cur:
                break
        load = max((x for x in pool if x["destination_kind"] == "shelter" and x["load_units"] <= 40), key=lambda x: sum(x["items"].values()))
        aid, best = load["assignment_id"], load["planned_volunteer_id"]
        v = pd.read_csv(ROOT / "data/processed/volunteers.csv")
        rival = next(x for x in v[(v.assignment_status == "available") & (v.vehicle_capacity_units >= load["load_units"])].volunteer_id if x != best)
        a, b = ("volunteer_a", best), ("volunteer_b", rival)
        for w in (a, b):
            self.api(w, "GET", "/auth/me")
        rs = self.parallel([((w, "POST", f"/assignments/{aid}/claim"), {}) for w in (a, b)])
        self.check("two volunteers claim one delivery and one gets it", sorted(r.status_code for r in rs) == [200, 409])
        w = a if rs[0].status_code == 200 else b
        self.check("the volunteer does not see the pickup code", "pickup_code" not in rs[(a, b).index(w)].json())
        self.check("delivery before pickup is refused (409)", self.api(w, "POST", f"/assignments/{aid}/deliver", expect=None).status_code == 409)
        code = next(x for x in self.api(("centre_operator", load["centre_id"]), "GET", f"/centres/{load['centre_id']}/assignments")["items"] if x["assignment_id"] == aid)["pickup_code"]
        self.api(w, "POST", f"/assignments/{aid}/pickup", {"confirmation_code": code})
        self.api(w, "POST", f"/assignments/{aid}/depart")

        sh = next(x for x in ov["shelters"] if x["shelter_id"] != load["destination_id"] and sum(y["items"].get("blankets", 0) for y in pool if y["destination_id"] == x["shelter_id"]) >= 30)["shelter_id"]
        req = next(x for x in self.api(("shelter_manager", sh), "GET", f"/shelters/{sh}")["requests"] if x["resource"] == "blankets")
        t = time.time()
        self.api(("shelter_manager", sh), "PATCH", f"/requests/{req['request_id']}", {"expected_version": req["version"], "received_elsewhere": max(25, int(req["outstanding_quantity"] * 0.8))})
        prop = self.until(lambda: next(iter(self.api(C, "GET", "/reallocation/proposals")["items"]), None), "a reallocation proposal", 1800)
        d = self.api(C, "GET", f"/reallocation/proposals/{prop['plan_id']}")
        self.out["reallocation"] = {"seconds_after_change": round(time.time() - t), "counts": d["changes"]["counts"], "explanation": d["changes"]["explanation"]}
        self.check("a changed need creates a proposal without approval", self.api(C, "GET", f"/plans/{pid}")["status"] == "approved")
        self.check("the load on the road stays untouched", d["changes"]["counts"]["in_transit_preserved"] == 1)
        self.check("the coordinator approves the revision", self.api(C, "POST", f"/reallocation/proposals/{prop['plan_id']}/approve", {})["status"] == "approved" and self.api(C, "GET", f"/plans/{pid}")["status"] == "superseded")
        mgr = ("shelter_manager", load["destination_id"])
        for _ in range(2):
            self.api(mgr, "POST", f"/assignments/{aid}/deliver")
        time.sleep(3)
        tot = {f: 0 for f in ("available", "reserved", "in_transit", "delivered", "unavailable", "written_off", "received_total")}
        sound = True
        for c in ov["centres"]:
            for i in self.api(C, "GET", f"/centres/{c['centre_id']}/inventory")["items"]:
                sound &= i["conserved"]
                for f in tot:
                    tot[f] += i[f]
        self.out["final_inventory"] = tot
        self.check("a delivery confirmed twice counts once", tot["delivered"] == sum(load["items"].values()))
        self.check("every unit is accounted for", sound and tot["received_total"] == sum(start.values()) == sum(v for f, v in tot.items() if f != "received_total"))
        au = [f"{x['action']} ({x['role']})" for x in reversed(self.api(C, "GET", f"/audit?entity=assignment&entity_id={aid}")["items"])]
        self.out["audit"] = au
        self.check("the audit trail ends with the delivery", "deliver" in au[-1])
        br = self.api(C, "GET", "/copilot/briefing")
        ch = self.api(C, "POST", "/copilot/chat", {"message": "Where is the greatest shortage?"})
        self.out["copilot"] = {"mode": ch.get("mode"), "model": ch.get("model"), "tools": ch.get("tools_used") or ch.get("tools")}
        self.check("the assistant answers and names its mode", bool(br) and bool(ch.get("mode")))

    # ---------------------------------------------------------------------------------------------- AWS only
    def cloud_evidence(self) -> None:
        self.say("7. Evidence from AWS")
        logs, t0 = self.t.c.s.client("logs"), int((time.time() - 24 * 3600) * 1000)
        for group in ("ApiLogs", "WorkerLogs"):
            ev = [e["message"] for p in logs.get_paginator("filter_log_events").paginate(logGroupName=self.t.resource(group), startTime=t0, filterPattern='"Max Memory Used"') for e in p["events"]]
            num = lambda rx: sorted(float(m[1]) for e in ev if (m := re.search(rx, e)))  # noqa: E731
            init, mem, dur = num(r"Init Duration: ([\d.]+) ms"), num(r"Max Memory Used: (\d+) MB"), num(r"\bBilled Duration: (\d+) ms")
            self.out[group] = {"invocations": len(ev), "cold_starts": len(init), "cold_start_ms": {"median": round(statistics.median(init)), "max": round(init[-1])} if init else None, "max_memory_mb": mem[-1] if mem else None,
                               "billed_seconds": round(sum(dur) / 1000, 1)}
            print(f"     {group}: {json.dumps(self.out[group])}")
        q = self.t.c.s.client("sqs").get_queue_attributes(QueueUrl=self.t.o["DeadLetterQueueUrl"], AttributeNames=["ApproximateNumberOfMessages"])["Attributes"]["ApproximateNumberOfMessages"]
        self.check("the dead-letter queue is empty", q == "0")
        types = sorted({r["ResourceType"] for p in self.t.c.s.client("cloudformation").get_paginator("list_stack_resources").paginate(StackName=self.t.c.stack) for r in p["StackResourceSummaries"] if r["ResourceStatus"].endswith("_COMPLETE")})
        self.out["deployed_resource_types"] = types


if __name__ == "__main__":
    a = D.parser(__doc__)
    a.add_argument("--local", action="store_true")
    a.add_argument("--workflow", action="store_true", help="also run the whole operation; changes the demonstration data")
    a.add_argument("--requests", type=int, default=200)
    a.add_argument("--workers", type=int, default=20)
    a.add_argument("--repeats", type=int, default=15)
    a.add_argument("--json")
    q = a.parse_args()
    f = Path(q.json or ROOT / f"data/processed/backend/verification_{'local' if q.local else 'aws'}.json")
    with (LocalTarget() if q.local else AwsTarget(q)) as target:
        r = Run(target)
        try:
            r.access()
            r.concurrency(q.requests, q.workers)
            r.latency(q.repeats)
            if q.workflow:
                r.workflow()
            if not q.local:
                r.cloud_evidence()
        except SystemExit as e:
            r.out["checks"][f"stopped: {e}"] = False
            print(f"  FAIL  stopped: {e}")
        r.out["passed"], n = all(r.out["checks"].values()), len(r.out["checks"])
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(r.out, indent=1))
    print(f"\n{'ALL CHECKS PASSED' if r.out['passed'] else 'SOME CHECKS FAILED'} ({sum(r.out['checks'].values())}/{n}) on {target.name}. Details: {f.relative_to(ROOT)}")
    raise SystemExit(not r.out["passed"])
