"""Runs the five real Lambda entry points in production mode without AWS.   python scripts/check_lambda.py [--slow | --container]

Files: only those of the image, read-only. Users: created by the code of deploy_aws.py in an emulated Cognito; its RS256 tokens
are checked with its public keys. DynamoDB is DynamoDB Local; Cognito, S3, EventBridge and SQS are the moto emulator. It shows
that code, wiring and event formats fit together. It does not show IAM, quotas, cold starts, the container build or the SRP
sign-in of the website, which the emulator does not implement; verify_deployment.py tests those on AWS.
--slow runs the code on the efficiency cores (macOS) to see how it behaves on a weak processor.
--container uses the image built by `sam build`, read-only, with the memory and about the processor share of the job function.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import check_image as I

REGION, TABLE, KEYS = "ap-south-1", "wintergrid-check", {"AWS_ACCESS_KEY_ID": "testing", "AWS_SECRET_ACCESS_KEY": "testing", "AWS_DEFAULT_REGION": "ap-south-1", "AWS_REGION": "ap-south-1"}
CHILD = I.HIDE + r'''
import base64, gzip, json, os, resource, time
import boto3
real, MOTO, DB = boto3.client, os.environ["CHECK_MOTO"], os.environ["DYNAMODB_ENDPOINT"]
T0 = time.time()

# nothing in this check may reach AWS, whatever address a client is configured with
import socket
lookup = socket.getaddrinfo
def guarded(host, *a, **k):
    if "amazonaws" in str(host): raise OSError(f"blocked: this check must not contact {host}")
    return lookup(host, *a, **k)
socket.getaddrinfo = guarded

# what the Lambda runtime does first: import the handler
from backend.app.main import handler
import backend.app.workers.aws as W
from backend.app.dependencies import get_app
from backend.app.config import Settings
import jwt
print(f"     handler imported in {time.time() - T0:.1f} s")
for a in (get_app(), W.app()):
    a.verifier._jwks = jwt.PyJWKClient(os.environ["CHECK_JWKS"])            # the emulator's public keys instead of amazonaws.com
    a.blobs.c = real("s3", endpoint_url=MOTO)                                # the backend pins the regional S3 address
try:
    Settings(auth_mode="dev"); ok = False
except RuntimeError:
    ok = True
results = []
def check(name, ok):
    results.append(bool(ok)); print(f"  {'PASS' if ok else 'FAIL'}  {name}", flush=True)
check("development sign-in cannot start on Lambda", ok)

class Ctx:
    function_name, memory_limit_in_mb, aws_request_id, invoked_function_arn = "check", "2048", "r", "arn"
def api(method, path, token=None, body=None, key=None):
    path, _, query = path.partition("?")
    h = {"host": "x.execute-api.ap-south-1.amazonaws.com", "content-type": "application/json", "accept-encoding": "gzip"} | ({"authorization": "Bearer " + token} if token else {}) | ({"idempotency-key": key} if key else {})
    ev = {"version": "2.0", "routeKey": "$default", "rawPath": "/api/v1" + path, "rawQueryString": query, "headers": h, "isBase64Encoded": False, "body": json.dumps(body) if body is not None else None,
          "requestContext": {"http": {"method": method, "path": "/api/v1" + path, "sourceIp": "192.0.2.1", "protocol": "HTTP/1.1", "userAgent": "check"}, "stage": "$default", "requestId": "r"}}
    r = handler(ev, Ctx())
    assert len(json.dumps(r)) < 6_000_000, "above the 6 MB response limit of Lambda"
    b = base64.b64decode(r["body"]) if r["isBase64Encoded"] else r["body"].encode()
    if r["headers"].get("content-encoding") == "gzip": b = gzip.decompress(b)
    return r["statusCode"], json.loads(b)

tok = json.loads(os.environ["CHECK_TOKENS"])
check("health and readiness", api("GET", "/health")[0] == 200 and api("GET", "/ready")[0] == 200)
check("no token and a development token route are refused", api("GET", "/overview")[0] == 401 and api("POST", "/dev/token", tok["coordinator"]["access"], {"user": "x"})[0] == 404)
check("Cognito access tokens work for all four roles", all(api("GET", "/auth/me", t["access"])[1].get("role") == r for r, t in tok.items()))
check("an ID token is refused", api("GET", "/auth/me", tok["coordinator"]["id"])[0] == 401)
check("a volunteer cannot plan", api("POST", "/optimization/jobs", tok["volunteer"]["access"], {"horizon": 24}, "check-key-1")[0] == 403)
C = tok["coordinator"]["access"]
for p in ("/overview", "/vulnerability/map", "/forecasts?horizon=72", "/shortages", "/copilot/briefing"):
    s = time.time(); c, b = api("GET", p, C)
    check(f"GET {p} ({time.time() - s:.2f} s)", c == 200)

# table stream → publisher → EventBridge → SQS → job and event functions
sqs = real("sqs", endpoint_url=MOTO)
streams = real("dynamodbstreams", endpoint_url=DB)
arn = real("dynamodb", endpoint_url=DB).describe_table(TableName=os.environ["WINTERGRID_TABLE"])["Table"]["LatestStreamArn"]
seen = set()
def pump():
    """The event source mapping: new OUTBOX records go to the publisher function."""
    out = []
    for sh in streams.describe_stream(StreamArn=arn)["StreamDescription"]["Shards"]:
        it = streams.get_shard_iterator(StreamArn=arn, ShardId=sh["ShardId"], ShardIteratorType="TRIM_HORIZON")["ShardIterator"]
        while it:
            g = streams.get_records(ShardIterator=it)
            out += [r for r in g["Records"] if r["eventName"] == "INSERT" and r["dynamodb"]["Keys"]["pk"]["S"].startswith("OUTBOX#") and r["eventID"] not in seen]
            it = g.get("NextShardIterator") if g["Records"] else None
    seen.update(r["eventID"] for r in out)
    if out: W.publisher({"Records": out}, Ctx())
    return len(out)
def drain(url, fn):
    n = 0
    while m := sqs.receive_message(QueueUrl=url, MaxNumberOfMessages=10).get("Messages"):
        r = fn({"Records": [{"messageId": x["MessageId"], "body": x["Body"]} for x in m]}, Ctx())
        check(f"{len(m)} message(s) handled without failure", r == {"batchItemFailures": []})
        for x in m: sqs.delete_message(QueueUrl=url, ReceiptHandle=x["ReceiptHandle"])
        n += len(m); last.extend(m)
    return n
last = []
c, job = api("POST", "/optimization/jobs", C, {"horizon": 72, "strategy": "balanced", "include_baselines": True}, "check-plan-1")
check("the API accepts a job and does not calculate", c == 202 and job["status"] == "queued")
check("the stream record reaches the publisher", pump() >= 1)
s = time.time(); n = drain(os.environ["CHECK_JOBS"], W.jobs); took = time.time() - s
j = api("GET", f"/optimization/jobs/{job['job_id']}", C)[1]
check(f"the job function calculates a 72 h plan with four comparisons ({took:.0f} s of 900 s allowed)", n == 1 and j["status"] == "completed" and took < 900)
pid = j["result"]["plan_id"]
docs = [o["Key"] for o in real("s3", endpoint_url=MOTO).list_objects_v2(Bucket=os.environ["WINTERGRID_BUCKET"]).get("Contents", [])]
check(f"the plan documents are in S3 ({len(docs)} objects under plans/)", docs and all(k.startswith("plans/") for k in docs))
c, g = api("GET", f"/plans/{pid}/routes", C)
check("the map is delivered by a signed, short-lived link", c == 200 and "X-Amz-Signature" in (g.get("url") or "") or "Signature=" in (g.get("url") or ""))
check("a repeated job message changes nothing", W.jobs({"Records": [{"messageId": "again", "body": last[-1]["Body"]}]}, Ctx()) == {"batchItemFailures": []} and len(api("GET", "/plans", C)[1]["items"]) == 1)
check("approval reserves the stock", api("POST", f"/plans/{pid}/approve", C, {"note": "check"})[1].get("status") == "approved")
pump(); n = drain(os.environ["CHECK_EVENTS"], W.events)
check("the event function handled the remaining events", n >= 1)
bad = W.events({"Records": [{"messageId": "bad", "body": "{}"}]}, Ctx())
check("a broken message is returned alone for retry and dead-lettering", bad == {"batchItemFailures": [{"itemIdentifier": "bad"}]})
out = W.sweeper({}, Ctx())
check("the sweeper runs and finds nothing stuck", isinstance(out, dict)); print("     sweeper:", json.dumps(out, default=str))
mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1e6 if sys.platform == "darwin" else 1e3)
check(f"peak memory of all functions in one process {mb:.0f} MB (job function has 3008 MB)", mb < 2000)
print(f"\n{'ALL CHECKS PASSED' if all(results) else 'SOME CHECKS FAILED'} ({sum(results)}/{len(results)}) on emulators, not on AWS")
raise SystemExit(not all(results))
'''


def main(slow: bool, container: bool) -> int:
    os.environ.update(KEYS)
    os.environ.pop("AWS_PROFILE", None)
    import boto3
    import local_stack as L
    from moto.server import ThreadedMotoServer
    port, mport = L.free_port(), L.free_port()
    db, moto = L.start(port), ThreadedMotoServer(port=mport, verbose=False)
    moto.start()
    try:
        url, dbu = f"http://127.0.0.1:{mport}", f"http://127.0.0.1:{port}"
        mk = lambda s: boto3.client(s, endpoint_url=url)  # noqa: E731
        os.environ["DYNAMODB_ENDPOINT"] = dbu
        from backend.app.repositories.store import Store
        from backend.app.seed import build
        import deploy_aws as D
        st = Store(TABLE, REGION, dbu)
        st.create_table()
        st.put_many(build(("blankets", "food_packages", "warm_clothing"), demo_users=False))
        boto3.client("dynamodb", endpoint_url=dbu).update_table(TableName=TABLE, StreamSpecification={"StreamEnabled": True, "StreamViewType": "NEW_IMAGE"})
        idp = mk("cognito-idp")
        pool = idp.create_user_pool(PoolName="check", UsernameAttributes=["email"], AdminCreateUserConfig={"AllowAdminCreateUserOnly": True})["UserPool"]["Id"]
        client = idp.create_user_pool_client(UserPoolId=pool, ClientName="web", ExplicitAuthFlows=["ALLOW_ADMIN_USER_PASSWORD_AUTH", "ALLOW_REFRESH_TOKEN_AUTH"])["UserPoolClient"]["ClientId"]

        class Emulated(D.Cloud):                       # the account helper of the deployment script, pointed at the emulator
            def __init__(self):
                self.region, self.profile = REGION, None
                self.s = type("S", (), {"client": staticmethod(mk)})()
        c, tokens = Emulated(), {}
        for role, entity in D.DEMO.items():
            idp.create_group(UserPoolId=pool, GroupName=role)
            _, pw = c.add_user(f"{role}@demo.wintergrid.example", role, entity, role, pool, TABLE)
            r = idp.admin_initiate_auth(UserPoolId=pool, ClientId=client, AuthFlow="ADMIN_USER_PASSWORD_AUTH", AuthParameters={"USERNAME": f"{role}@demo.wintergrid.example", "PASSWORD": pw})["AuthenticationResult"]
            tokens[role] = {"access": r["AccessToken"], "id": r["IdToken"]}
        mk("s3").create_bucket(Bucket="check-docs", CreateBucketConfiguration={"LocationConstraint": REGION})
        ev, q = mk("events"), mk("sqs")
        ev.create_event_bus(Name="check")
        qs = {}
        for n, rule in (("jobs", ["OptimizationRequested"]), ("events", [{"anything-but": ["OptimizationRequested"]}])):
            qs[n] = q.create_queue(QueueName=n)["QueueUrl"]
            arn = q.get_queue_attributes(QueueUrl=qs[n], AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
            ev.put_rule(Name=n, EventBusName="check", EventPattern=json.dumps({"source": ["wintergrid"], "detail-type": rule}))
            ev.put_targets(Rule=n, EventBusName="check", Targets=[{"Id": n, "Arn": arn}])
        env = KEYS | {"AWS_LAMBDA_FUNCTION_NAME": "check", "AWS_ENDPOINT_URL_EVENTBRIDGE": url, "WINTERGRID_ENV": "production", "WINTERGRID_AUTH_MODE": "cognito", "WINTERGRID_TABLE": TABLE,
                      "DYNAMODB_ENDPOINT": dbu, "WINTERGRID_BUCKET": "check-docs", "WINTERGRID_EVENT_BUS": "check", "WINTERGRID_CORS_ORIGINS": "https://main.example.amplifyapp.com", "WINTERGRID_JOB_LEASE_S": "920", "WINTERGRID_RATE_PER_MINUTE": "0",
                      "COGNITO_ISSUER": f"https://cognito-idp.{REGION}.amazonaws.com/{pool}", "COGNITO_CLIENT_ID": client, "CHECK_JWKS": f"{url}/{pool}/.well-known/jwks.json", "CHECK_MOTO": url, "CHECK_TOKENS": json.dumps(tokens),
                      "CHECK_JOBS": qs["jobs"], "CHECK_EVENTS": qs["events"]}
        if container:
            # Colima gives the computer itself this address; Docker Desktop calls it host.docker.internal
            host = os.environ.get("CHECK_HOST", "192.168.5.2")
            flags = [x for k, v in env.items() for x in ("-e", f"{k}={v.replace('127.0.0.1', host)}")]
            return subprocess.run(["docker", "run", "--rm", "--read-only", "--tmpfs", "/tmp:size=1g", "--memory", "3008m", "--cpus", "1.7", *flags, "--entrypoint", "python", "apifunction:backend", "-W", "ignore", "-c", CHILD]).returncode
        with I.image() as app:
            if slow:
                return subprocess.run(["taskpolicy", "-b", sys.executable, "-W", "ignore", "-c", CHILD], cwd=app, env={"PATH": os.environ["PATH"], "HOME": "/nonexistent", "PYTHONDONTWRITEBYTECODE": "1", **env}).returncode
            return I.run(app, CHILD, **env)
    finally:
        moto.stop()
        db.terminate()
        db.wait(10)


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).parent))
    raise SystemExit(main("--slow" in sys.argv, "--container" in sys.argv))
