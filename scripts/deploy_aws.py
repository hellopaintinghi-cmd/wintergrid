"""Puts WinterGrid on AWS in small, separate steps. It uses your own AWS profile and never asks for or stores AWS keys.

    python scripts/deploy_aws.py check                                  # reads only: account, tools, quotas
    python scripts/deploy_aws.py costs                                  # what is created and what it costs; contacts nothing
    python scripts/deploy_aws.py site     --authorize ACCOUNT_ID        # Amplify app without content; fixes the web address
    python scripts/deploy_aws.py backend  --authorize ACCOUNT_ID [--email you@example.org] [--ai]   # sam build + sam deploy
    python scripts/deploy_aws.py data     --authorize ACCOUNT_ID        # synthetic demonstration records
    python scripts/deploy_aws.py users    --authorize ACCOUNT_ID        # four demonstration accounts, one per role
    python scripts/deploy_aws.py publish  --authorize ACCOUNT_ID        # builds and uploads the website
    python scripts/verify_deployment.py   --authorize ACCOUNT_ID        # tests the result on AWS
    python scripts/deploy_aws.py demo     --authorize ACCOUNT_ID        # calculates the two stored plans of the guided demo
    python scripts/deploy_aws.py reset    --authorize ACCOUNT_ID        # demonstration data back to the start
    python scripts/deploy_aws.py lock     --authorize ACCOUNT_ID        # disables the demonstration accounts
    python scripts/deploy_aws.py remove   --authorize ACCOUNT_ID        # deletes everything, including data

--authorize must be the number of the signed-in account. It is the explicit permission for steps that change the account.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TAGS = {"Project": "WinterGrid", "Environment": "demonstration", "DataStatus": "synthetic"}
SPA = r"</^[^.]+$|\.(?!(css|gif|ico|jpg|js|json|mjs|png|svg|txt|webp|woff|woff2)$)([^.]+$)/>"
DEMO = {"coordinator": "", "centre_operator": "DC01", "shelter_manager": "SH01", "volunteer": "V002"}
COSTS = """Services in the stack and public list prices for ap-south-1 (AWS price list, read 19 December 2026; taxes and free tiers not included):

  Lambda (5 functions, arm64)    $0.0000133334 per GB-second, $0.20 per million requests
  API Gateway HTTP API           $1.05 per million requests
  DynamoDB on demand             $0.71 per million writes, $0.1425 per million reads, first 25 GB storage free
  ECR (container images)         $0.10 per GB and month
  SQS / EventBridge              $0.40 / $1.00 per million
  Cognito (Essentials)           $0.015 per monthly user above the free tier
  Amplify Hosting                $0.023 per GB stored, $0.15 per GB delivered
  S3, SNS, CloudWatch            small storage, e-mail, log and alarm charges
  Bedrock                        only with --ai, billed per token

What drives the bill of this demonstration:
  - One 72-hour plan is one job of up to 15 min at 2.94 GB: at most 2,643 GB-seconds, about $0.035.
  - The sweeper runs every 2 minutes all the time: 21,600 runs a month. At 0.5 GB and an assumed 1 second each this is about $0.15.
  - A timer keeps four API Lambdas loaded: 34,560 runs a month of 0.5 s at 2 GB, about $0.46.
  - Nothing in the stack has a fixed hourly price (no servers, NAT gateway, load balancer or provisioned capacity).
These are calculations from list prices, not a measured bill. The optional budget sends warnings; it does not stop charges.
"""


def say(x: str) -> None:
    print(x, flush=True)


class Cloud:
    """The account, the stack and its outputs."""

    def __init__(self, q):
        import boto3
        self.stage, self.region, self.stack = q.stage, q.region, f"wintergrid-{q.stage}"
        self.s = boto3.Session(profile_name=q.profile, region_name=q.region)
        self.profile = q.profile

    def account(self) -> str:
        from botocore.exceptions import BotoCoreError, ClientError
        try:
            i = self.s.client("sts").get_caller_identity()
        except (BotoCoreError, ClientError) as e:
            sys.exit(f"No usable AWS sign-in ({type(e).__name__}). Run `aws login` or `aws configure sso` yourself, then try again.")
        self.arn = i["Arn"]
        return i["Account"]

    def authorize(self, number: str | None) -> None:
        a = self.account()
        if number != a:
            sys.exit(f"This step changes AWS account {a} ({self.arn}) in {self.region}. Nothing was done. To allow it, repeat with --authorize {a}")
        if self.arn.endswith(":root"):
            say("Warning: this is the root user of the account. Use an administrator role or IAM Identity Center user instead.")

    def outputs(self) -> dict:
        from botocore.exceptions import ClientError
        try:
            s = self.s.client("cloudformation").describe_stacks(StackName=self.stack)["Stacks"][0]
        except ClientError:
            sys.exit(f"The stack {self.stack} does not exist in {self.region}. Run the backend step first.")
        if not s["StackStatus"].endswith("_COMPLETE") or "ROLLBACK" in s["StackStatus"] and s["StackStatus"] != "UPDATE_ROLLBACK_COMPLETE":
            sys.exit(f"The stack {self.stack} is {s['StackStatus']}. Look at its events in the CloudFormation console.")
        return {o["OutputKey"]: o["OutputValue"] for o in s["Outputs"]}

    # -------------------------------------------------------------- website
    def app(self) -> dict | None:
        for p in self.s.client("amplify").get_paginator("list_apps").paginate():
            for a in p["apps"]:
                if a["name"] == self.stack:
                    return a
        return None

    def origin(self) -> str | None:
        a = self.app()
        return f"https://main.{a['defaultDomain']}" if a else None

    # -------------------------------------------------------------- people
    def add_user(self, email: str, role: str, entity: str, name: str, pool: str, table: str) -> tuple[str, str]:
        """Creates or renews one account with a random password. No e-mail is sent. Returns (sub, password)."""
        from backend.app.seed import user_item
        c, pw = self.s.client("cognito-idp"), f"Wg1-{secrets.token_urlsafe(18)}"
        try:
            u = c.admin_create_user(UserPoolId=pool, Username=email, MessageAction="SUPPRESS", UserAttributes=[{"Name": "email", "Value": email}])["User"]["Attributes"]
        except c.exceptions.UsernameExistsException:
            u = c.admin_get_user(UserPoolId=pool, Username=email)["UserAttributes"]
        sub = next(a["Value"] for a in u if a["Name"] == "sub")
        c.admin_set_user_password(UserPoolId=pool, Username=email, Password=pw, Permanent=True)
        c.admin_enable_user(UserPoolId=pool, Username=email)
        c.admin_add_user_to_group(UserPoolId=pool, Username=email, GroupName=role)
        self.store(table).put_many([user_item(sub, role, entity, name)])
        return sub, pw

    def store(self, table: str):
        """The same access code as the backend, with the profile of the person who runs this script."""
        from backend.app.repositories.store import Store
        if self.profile:
            os.environ["AWS_PROFILE"] = self.profile
        return Store(table, self.region, os.environ.get("DYNAMODB_ENDPOINT", ""))


def headers_yaml() -> str:
    """customHttp.yml holds the monorepo form for Git builds; an app without Git needs the plain form."""
    import yaml
    return yaml.safe_dump({"customHeaders": yaml.safe_load((ROOT / "customHttp.yml").read_text())["applications"][0]["customHeaders"]}, sort_keys=False, width=10_000)


def sh(*cmd: str, cwd: Path = ROOT, **env: str) -> None:
    say("$ " + " ".join(cmd))
    r = subprocess.run(cmd, cwd=cwd, env={**os.environ, **env})
    if r.returncode:
        sys.exit(f"{cmd[0]} stopped with code {r.returncode}")


def access_file(c: Cloud) -> Path:
    return ROOT / f".local/demo-access-{c.stage}.json"


def secret_json(p: Path, data: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    with os.fdopen(os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(data, f, indent=1)
    p.chmod(0o600)


# ---------------------------------------------------------------------------------------------------------------- steps
def check(c: Cloud, q) -> None:
    missing = [f"{t} ({why})" for t, why in (("aws", "brew install awscli"), ("sam", "brew install aws-sam-cli"), ("docker", "Docker Desktop, or brew install colima docker"), ("node", "brew install node")) if not shutil.which(t)]
    if shutil.which("docker") and subprocess.run(["docker", "info"], capture_output=True).returncode:
        missing.append("a running Docker engine (start Docker Desktop or `colima start`)")
    say("Tools: " + ("all available" if not missing else "missing " + "; ".join(missing)))
    a = c.account()
    say(f"Signed in to account {a} as {c.arn}, region {c.region}")
    lim = c.s.client("lambda").get_account_settings()["AccountLimit"]["ConcurrentExecutions"]
    say(f"Parallel Lambda executions allowed: {lim}" + (". This is low: ask for an increase in Service Quotas before several people use the demo." if lim < 50 else ""))
    from botocore.exceptions import ClientError
    try:
        s = c.s.client("cloudformation").describe_stacks(StackName=c.stack)["Stacks"][0]["StackStatus"]
    except ClientError:
        s = "not created yet"
    say(f"Stack {c.stack}: {s}\nWebsite: {c.origin() or 'not created yet'}")
    if missing:
        sys.exit(1)


def site(c: Cloud, q) -> None:
    amp, a = c.s.client("amplify"), c.app()
    cfg = {"customRules": [{"source": SPA, "target": "/index.html", "status": "200"}], "customHeaders": headers_yaml()}
    if a:
        amp.update_app(appId=a["appId"], **cfg)
    else:
        a = amp.create_app(name=c.stack, platform="WEB", tags=TAGS, **cfg)["app"]
        amp.create_branch(appId=a["appId"], branchName="main", stage="PRODUCTION", enableAutoBuild=False, tags=TAGS)
    say(f"The website will be {c.origin()} (empty until the publish step)")


def backend(c: Cloud, q) -> None:
    origin = c.origin() or sys.exit("Run the site step first: the API must know the address of the website.")
    p = ["--profile", c.profile] if c.profile else []
    sh("sam", "build", "--template-file", "aws/template.yaml")
    sh("sam", "deploy", "--stack-name", c.stack, "--region", c.region, *p, "--resolve-s3", "--resolve-image-repos", "--capabilities", "CAPABILITY_IAM", "--no-fail-on-empty-changeset",
       "--no-confirm-changeset" if q.yes else "--confirm-changeset", "--tags", *[f"{k}={v}" for k, v in TAGS.items()],
       "--parameter-overrides", f"Stage={c.stage}", f"FrontendOrigin={origin}", f"AiProvider={'bedrock' if q.ai else 'none'}", f"MonthlyBudgetUsd={q.budget}", *([f"AlertEmail={q.email}"] if q.email else []))
    say(json.dumps(c.outputs(), indent=1))


def data(c: Cloud, q) -> None:
    from backend.app.seed import build
    s = c.store(c.outputs()["TableName"])
    if next(s.query_all("TYPE#CENTRE", index="g1"), None):
        return say("The table already has its demonstration records; nothing was changed. Use reset to start again.")
    items = build(("blankets", "food_packages", "warm_clothing"), demo_users=False)
    s.put_many(items)
    say(f"Wrote {len(items)} synthetic records to {s.table}")


def users(c: Cloud, q) -> None:
    o, out = c.outputs(), {}
    for role, entity in DEMO.items():
        email = f"{role.replace('_', '-')}@demo.wintergrid.example"                    # .example can never receive mail
        _, pw = c.add_user(email, role, entity, f"Demonstration {role.replace('_', ' ')}", o["UserPoolId"], o["TableName"])
        out[role] = {"email": email, "password": pw, "linked_to": entity or "all centres and shelters"}
    secret_json(access_file(c), {"website": c.origin(), "note": "Synthetic demonstration. Send only through a private channel.", "accounts": out})
    say(f"Created {len(out)} accounts. The random passwords are only in {access_file(c).relative_to(ROOT)} (readable by you, ignored by Git).")


def lock(c: Cloud, q) -> None:
    idp, pool = c.s.client("cognito-idp"), c.outputs()["UserPoolId"]
    for role in DEMO:
        email = f"{role.replace('_', '-')}@demo.wintergrid.example"
        idp.admin_user_global_sign_out(UserPoolId=pool, Username=email)
        idp.admin_disable_user(UserPoolId=pool, Username=email)
    say("The demonstration accounts are disabled. Access tokens already issued stay valid for up to 60 minutes. The users step enables the accounts again with new passwords.")


def publish(c: Cloud, q) -> None:
    amp, a, o = c.s.client("amplify"), c.app() or sys.exit("Run the site step first."), c.outputs()
    sh("npm", "ci", "--no-audit", "--no-fund", cwd=ROOT / "frontend")
    sh("npm", "run", "build", cwd=ROOT / "frontend", VITE_API_URL=o["ApiUrl"], VITE_AUTH_MODE="cognito", VITE_COGNITO_USER_POOL_ID=o["UserPoolId"], VITE_COGNITO_CLIENT_ID=o["UserPoolClientId"])
    dist, buf = ROOT / "frontend/dist", io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(dist.rglob("*")):
            if f.is_file() and f.suffix != ".map":
                z.write(f, f.relative_to(dist).as_posix())
    d = amp.create_deployment(appId=a["appId"], branchName="main")
    urllib.request.urlopen(urllib.request.Request(d["zipUploadUrl"], buf.getvalue(), {"Content-Type": "application/zip"}, method="PUT"), timeout=300)
    amp.start_deployment(appId=a["appId"], branchName="main", jobId=d["jobId"])
    for _ in range(120):
        st = amp.get_job(appId=a["appId"], branchName="main", jobId=d["jobId"])["job"]["summary"]["status"]
        if st in ("SUCCEED", "FAILED", "CANCELLED"):
            break
        time.sleep(3)
    if st != "SUCCEED":
        sys.exit(f"Amplify reports {st}")
    with urllib.request.urlopen(c.origin(), timeout=30) as r:
        if r.status != 200 or b"WinterGrid" not in r.read():
            sys.exit("Amplify finished, but the website does not answer as expected")
    say(f"{c.origin()} answers with the WinterGrid website")


def reset(c: Cloud, q) -> None:
    """Deletes operational records of a purely synthetic table and seeds it again. Accounts and their links stay."""
    table = c.outputs()["TableName"]
    db = c.s.client("dynamodb", endpoint_url=os.environ.get("DYNAMODB_ENDPOINT") or None)
    if db.describe_table(TableName=table)["Table"].get("DeletionProtectionEnabled"):
        sys.exit("This table is protected (RetainData=true), so it is treated as real operations. Nothing was deleted.")
    s = c.store(table)
    if any(x.get("data_type") != "synthetic" for x in s.query_all("TYPE#CENTRE", index="g1")):
        sys.exit("The table has centres that are not marked synthetic. Nothing was deleted.")
    n = wipe(db, table)
    data(c, q)
    say(f"Removed {n} old records")


def wipe(db, table: str) -> int:
    """Everything except user records. Centres go last, so an interrupted reset is never mistaken for a seeded table."""
    keys = [i for p in db.get_paginator("scan").paginate(TableName=table, ProjectionExpression="pk, sk", ConsistentRead=True) for i in p["Items"] if not i["pk"]["S"].startswith("USER#")]
    for k in range(0, len(keys), 25):
        ask = {table: [{"DeleteRequest": {"Key": i}} for i in keys[k:k + 25]]}
        while ask:
            ask = db.batch_write_item(RequestItems=ask).get("UnprocessedItems")
    return len(keys)


def sign_in(o: dict, email: str, password: str) -> dict:
    """Tokens through the website's own sign-in library (SRP). The password travels over stdin, not in the process list."""
    ask = {"userPoolId": o["UserPoolId"], "clientId": o["UserPoolClientId"], "username": email, "password": password}
    r = subprocess.run(["node", "scripts/cognito-token.mjs"], cwd=ROOT / "frontend", input=json.dumps(ask), capture_output=True, text=True, timeout=60)
    if r.returncode:
        sys.exit("Cognito sign-in failed: " + r.stderr.strip()[-300:])
    return json.loads(r.stdout)


def demo(c: Cloud, q) -> None:
    import prepare_demo
    if not access_file(c).exists():
        sys.exit("Run the users step first.")
    a, o = json.loads(access_file(c).read_text())["accounts"]["coordinator"], c.outputs()
    if code := prepare_demo.main(o["ApiUrl"].removesuffix("/api/v1"), sign_in(o, a["email"], a["password"])["access"]):
        sys.exit(code)


def remove(c: Cloud, q) -> None:
    o = c.outputs()
    if input(f"This deletes the stack {c.stack}, its users, data, stored plans and the website in account {c.account()}. It cannot be undone. Type {c.stack} to continue: ") != c.stack:
        sys.exit("Nothing was deleted.")
    sh("sam", "delete", "--stack-name", c.stack, "--region", c.region, "--no-prompts", *(["--profile", c.profile] if c.profile else []))
    s3 = c.s.resource("s3").Bucket(o["DocumentsBucket"])
    s3.objects.all().delete()
    s3.delete()
    if a := c.app():
        c.s.client("amplify").delete_app(appId=a["appId"])
    access_file(c).unlink(missing_ok=True)
    say("Removed. `sam` may leave its own shared bucket aws-sam-cli-managed-default, which other projects can use too.")


STEPS = {"check": check, "site": site, "backend": backend, "data": data, "users": users, "publish": publish, "demo": demo, "reset": reset, "lock": lock, "remove": remove}


def parser(doc: str) -> argparse.ArgumentParser:
    a = argparse.ArgumentParser(description=doc, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--stage", default="dev")
    a.add_argument("--region", default="ap-south-1")
    a.add_argument("--profile", default=os.environ.get("AWS_PROFILE"))
    a.add_argument("--authorize", metavar="ACCOUNT_ID")
    return a


if __name__ == "__main__":
    a = parser(__doc__)
    a.add_argument("step", choices=["costs", *STEPS])
    a.add_argument("--email", default="", help="for alarms and budget warnings; the owner must confirm it")
    a.add_argument("--budget", type=int, default=10, help="monthly warning level in USD")
    a.add_argument("--ai", action="store_true", help="copilot with Amazon Bedrock, billed per token")
    a.add_argument("--yes", action="store_true", help="do not ask again before CloudFormation applies the change set")
    q = a.parse_args()
    if not re.fullmatch(r"[a-z][a-z0-9]{1,9}", q.stage):
        sys.exit("the stage needs 2 to 10 lowercase letters or digits")
    if q.step == "costs":
        sys.exit(print(COSTS))
    cloud = Cloud(q)
    if q.step != "check":
        cloud.authorize(q.authorize)
    STEPS[q.step](cloud, q)
