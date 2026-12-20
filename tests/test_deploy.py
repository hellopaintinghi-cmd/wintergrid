"""The deployment and verification scripts, against emulators. These tests do not prove a deployment."""
import importlib.metadata as md
import json
import re
import stat
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import boto3
import pytest
import yaml
from moto import mock_aws

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import deploy_aws as D  # noqa: E402
import verify_deployment as V  # noqa: E402

Q = NS(stage="dev", region="ap-south-1", profile=None, authorize="123456789012", email="", budget=10, ai=False, yes=False)


@pytest.fixture
def aws(monkeypatch):
    for k in ("AWS_PROFILE", "DYNAMODB_ENDPOINT"):
        monkeypatch.delenv(k, raising=False)
    for k in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(k, "testing")
    with mock_aws():
        yield


@pytest.fixture
def cloud(aws, monkeypatch, tmp_path):
    """A stack made of emulated services, with the table seeded like a fresh deployment."""
    from backend.app.repositories.store import Store
    idp = boto3.client("cognito-idp", region_name=Q.region)
    pool = idp.create_user_pool(PoolName="p", UsernameAttributes=["email"])["UserPool"]["Id"]
    for r in D.DEMO:
        idp.create_group(UserPoolId=pool, GroupName=r)
    Store("wintergrid-dev", Q.region).create_table()
    c = D.Cloud(Q)
    monkeypatch.setattr(c, "outputs", lambda: {"TableName": "wintergrid-dev", "UserPoolId": pool, "UserPoolClientId": "client", "ApiUrl": "https://api.example/api/v1"})
    monkeypatch.setattr(c, "origin", lambda: "https://main.example.amplifyapp.com")
    monkeypatch.setattr(D, "access_file", lambda c: tmp_path / "access.json")
    monkeypatch.setattr(D, "ROOT", tmp_path)
    c.idp, c.pool, c.access = idp, pool, tmp_path / "access.json"
    return c


def test_image_packages_are_pinned_and_tested_here():
    """The image installs exactly the versions that this test run uses."""
    lock = dict(x.split("==") for x in (ROOT / "aws/requirements.lock").read_text().splitlines() if x and not x.startswith("#"))
    assert "requirements.lock" in (ROOT / "aws/Dockerfile").read_text()
    for line in (ROOT / "backend/requirements.txt").read_text().splitlines():
        if line and not line.startswith("#") and 'platform_system != "Linux"' not in line:
            assert re.split(r"[\[>=;]", line)[0].lower() in lock, line
    differ = {k: (v, md.version(k)) for k, v in lock.items() if k != "xgboost-cpu" and v != md.version(k)}
    assert not differ and lock["xgboost-cpu"] == md.version("xgboost")


def test_wrong_or_missing_account_number_changes_nothing(aws):
    for n in (None, "000000000000"):
        with pytest.raises(SystemExit, match="Nothing was done"):
            D.Cloud(Q).authorize(n)
    D.Cloud(Q).authorize("123456789012")


def test_hosting_rules_match_the_repository():
    h = yaml.safe_load(D.headers_yaml())["customHeaders"]
    assert h == yaml.safe_load((ROOT / "customHttp.yml").read_text())["applications"][0]["customHeaders"]
    assert any(x["key"] == "Content-Security-Policy" and "frame-ancestors 'none'" in x["value"] for x in h[0]["headers"])
    assert json.dumps(D.SPA)[1:-1] in (ROOT / "aws/deployment.md").read_text()


def test_interrupted_seeding_can_be_repeated(cloud, capsys):
    from backend.app.seed import build
    items = build(("blankets", "food_packages", "warm_clothing"), demo_users=False)
    last = [i["pk"] for i in items if i["pk"].startswith("CENTRE#") and i["sk"] == "META"]
    assert [i["pk"] for i in items[-len(last):]] == last
    s = cloud.store("wintergrid-dev")
    s.put_many(items[:200])                                               # stopped half way
    D.data(cloud, Q)
    count = lambda: s.c.scan(TableName="wintergrid-dev", Select="COUNT")["Count"]  # noqa: E731
    assert count() == len(items)
    D.data(cloud, Q)
    assert count() == len(items) and "nothing was changed" in capsys.readouterr().out


def test_demo_users_have_one_role_and_secret_passwords(cloud, capsys):
    D.users(cloud, Q)
    out, f = capsys.readouterr().out, json.loads(cloud.access.read_text())
    assert stat.S_IMODE(cloud.access.stat().st_mode) == 0o600 and set(f["accounts"]) == set(D.DEMO)
    for role, a in f["accounts"].items():
        assert a["password"] not in out and len(a["password"]) >= 24
        assert [g["GroupName"] for g in cloud.idp.admin_list_groups_for_user(UserPoolId=cloud.pool, Username=a["email"])["Groups"]] == [role]
    D.lock(cloud, Q)
    assert not any(u["Enabled"] for u in cloud.idp.list_users(UserPoolId=cloud.pool)["Users"])
    old = f["accounts"]["volunteer"]["password"]
    D.users(cloud, Q)                                                     # again: enabled, new passwords, no second account
    assert json.loads(cloud.access.read_text())["accounts"]["volunteer"]["password"] != old
    assert len(cloud.idp.list_users(UserPoolId=cloud.pool)["Users"]) == 4 and all(u["Enabled"] for u in cloud.idp.list_users(UserPoolId=cloud.pool)["Users"])


def test_reset_keeps_users_and_refuses_real_data(cloud):
    D.data(cloud, Q)
    D.users(cloud, Q)
    s = cloud.store("wintergrid-dev")
    s.put_many([{"pk": "RES#1", "sk": "META"}, {"pk": "AUDIT#x", "sk": "1"}])
    stock = s.get("CENTRE#DC01", "INV#blankets")
    s.put_many([stock | {"available": 1}])
    D.reset(cloud, Q)
    assert s.get("RES#1", "META") is None and s.get("CENTRE#DC01", "INV#blankets")["available"] == stock["available"]
    assert s.c.scan(TableName="wintergrid-dev", FilterExpression="begins_with(pk, :u)", ExpressionAttributeValues={":u": {"S": "USER#"}})["Count"] == 4
    s.put_many([s.get("CENTRE#DC01", "META") | {"data_type": "operational"}, {"pk": "RES#2", "sk": "META"}])
    with pytest.raises(SystemExit, match="Nothing was deleted"):
        D.reset(cloud, Q)
    assert s.get("RES#2", "META")


def test_temporary_verification_accounts_are_removed(cloud, monkeypatch):
    monkeypatch.setattr(V.D, "Cloud", lambda q: cloud)
    monkeypatch.setattr(V.AwsTarget, "sign_in", lambda self, email, pw: {"access": "a", "id": "i"})
    people = lambda: cloud.idp.list_users(UserPoolId=cloud.pool)["Users"]  # noqa: E731
    with pytest.raises(RuntimeError):
        with V.AwsTarget(Q) as t:
            assert len(people()) == len(V.ROLES)
            t.token("centre_operator", "DC03")
            assert cloud.store("wintergrid-dev").get(f"USER#{t.people['centre_operator']['sub']}", "PROFILE")["centre_id"] == "DC03"
            raise RuntimeError("a check failed")
    assert not people() and cloud.store("wintergrid-dev").c.scan(TableName="wintergrid-dev", Select="COUNT")["Count"] == 0


def test_budget_is_a_warning_for_the_given_address():
    from test_aws_template import R, T
    b = R["Budget"]
    assert b["Condition"] == "HasEmail" and len(b["Properties"]["NotificationsWithSubscribers"]) == 3
    assert "not stop" in T["Parameters"]["MonthlyBudgetUsd"]["Description"]
    assert T["Globals"]["Function"]["Architectures"] == ["arm64"]
