"""Static checks of aws/template.yaml. They do not prove a deployment."""
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from backend.app.repositories.store import table_definition

ROOT = Path(__file__).resolve().parents[1]


class L(yaml.SafeLoader):
    pass


L.add_multi_constructor("!", lambda ld, tag, n: {tag: ld.construct_scalar(n) if isinstance(n, yaml.ScalarNode) else ld.construct_sequence(n, True) if isinstance(n, yaml.SequenceNode) else ld.construct_mapping(n, True)})
TEXT = (ROOT / "aws/template.yaml").read_text()
T = yaml.load(TEXT, L)
R = T["Resources"]
FN = {k: v["Properties"] for k, v in R.items() if v["Type"] == "AWS::Serverless::Function"}


def test_cfn_lint():
    r = subprocess.run([str(Path(sys.executable).parent / "cfn-lint"), str(ROOT / "aws/template.yaml")], capture_output=True, text=True,
                       close_fds=False)  # posix_spawn: on macOS, fork can crash the child when other tests left native threads running
    assert r.returncode == 0, r.stdout + r.stderr


def test_table_matches_local_definition():
    d, t = table_definition("x"), R["Table"]["Properties"]
    srt = lambda x: sorted(x, key=lambda a: json.dumps(a, sort_keys=True))  # noqa: E731
    assert srt(t["AttributeDefinitions"]) == srt(d["AttributeDefinitions"]) and t["KeySchema"] == d["KeySchema"] and t["GlobalSecondaryIndexes"] == d["GlobalSecondaryIndexes"]


def test_permissions_are_narrow():
    for k in ("TableAccess", "DocumentsRead", "EventPublish", "AlertPublish", "ModelInvoke"):
        for s in R[k]["Properties"]["PolicyDocument"]["Statement"]:
            assert all("*" not in a for a in s["Action"]) and s["Resource"] != "*"
    assert "dynamodb:Scan" not in TEXT and "dynamodb:Delete" not in TEXT


def test_timeouts_and_leases():
    v = lambda q: R[q]["Properties"]["VisibilityTimeout"]  # noqa: E731
    lease = int(T["Globals"]["Function"]["Environment"]["Variables"]["WINTERGRID_JOB_LEASE_S"])
    assert FN["JobFunction"]["Timeout"] < lease < v("JobQueue") and v("EventQueue") >= 6 * FN["EventFunction"]["Timeout"] and FN["ApiFunction"]["Timeout"] < 30


@pytest.mark.parametrize("fn", FN)
def test_handlers_exist(fn):
    import backend.app.workers.aws as W
    path = FN[fn]["ImageConfig"]["Command"][0]
    assert path == "backend.app.main.handler" or callable(getattr(W, path.rsplit(".", 1)[1]))


def test_only_health_routes_are_public():
    public = [e["Properties"]["Path"] for e in FN["ApiFunction"]["Events"].values() if e["Properties"].get("Auth", {}).get("Authorizer") == "NONE"]
    assert sorted(public) == ["/api/v1/health", "/api/v1/ready"]


def test_no_secrets_or_yaml_aliases():
    assert "AKIA" not in TEXT and "Password:" not in TEXT
    assert not [e for e in yaml.parse(TEXT, Loader=L) if isinstance(e, yaml.AliasEvent)]                   # unsupported by CloudFormation


def test_http_api_event_reaches_the_app(app, monkeypatch):
    """A payload-2.0 event, as API Gateway sends it, through Mangum."""
    from mangum import Mangum
    from backend.app.main import create_api
    ev = {"version": "2.0", "routeKey": "GET /api/v1/health", "rawPath": "/api/v1/health", "rawQueryString": "", "headers": {"host": "x"}, "isBase64Encoded": False,
          "requestContext": {"http": {"method": "GET", "path": "/api/v1/health", "sourceIp": "1.2.3.4", "protocol": "HTTP/1.1"}, "stage": "$default"}}
    r = Mangum(create_api(app.cfg), lifespan="off")(ev, None)
    assert r["statusCode"] == 200 and json.loads(r["body"]) == {"status": "ok"}
