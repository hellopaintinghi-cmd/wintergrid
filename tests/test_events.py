import json

import pytest
from conftest import C, OP, SH, ctx, mini_plan, settle

from backend.app.errors import Unprocessable
from backend.app.events.handlers import validate
from backend.app.events.outbox import MAX_ATTEMPTS, Outbox, eventbridge_sender
from backend.app.repositories.store import Tx
from backend.app.services.core import emit


def fire(app, type_="DonationRegistered", entities=None, data=None, eid=None):
    tx = Tx(app.store)
    i = emit(tx, ctx(), type_, entities or {"centre_id": "DC01"}, data or {"items": {"blankets": 1}, "status": "incoming"}, event_id=eid)
    tx.commit()
    return app.store.get(f"OUTBOX#{i}")


def test_event_envelope(app):
    e = fire(app)["event"]
    validate(e)
    assert {"event_id", "event_type", "timestamp", "schema_version", "entities", "correlation_id", "versions"} <= set(e)
    for bad in ({"event_type": "Nope"}, {"schema_version": "2.0"}):
        with pytest.raises(Unprocessable):
            validate(e | bad)
    with pytest.raises(Unprocessable):
        validate({k: v for k, v in e.items() if k != "event_id"})


def test_event_is_stored_with_the_change_or_not_at_all(app):
    from backend.app.errors import InsufficientStock
    n = len(list(app.store.query_all("OUTBOX#pending", index="g2")))
    with pytest.raises(InsufficientStock):
        app.inventory.adjust(ctx(), "DC01", "blankets", "write_off", 10 ** 5, None, "x", None)
    assert len(list(app.store.query_all("OUTBOX#pending", index="g2"))) == n


def test_publish_failure_recovers(app):
    settle(app)
    item, sent = fire(app), []

    def broken(ev):
        raise ConnectionError("bus down")
    assert Outbox(app.store, broken).drain() == {"published": 0, "failed": 1}
    assert app.store.get(item["pk"])["last_error"].startswith("ConnectionError")
    assert Outbox(app.store, sent.append).drain()["published"] == 1 and sent[0]["event_id"] == item["event"]["event_id"]
    assert Outbox(app.store, sent.append).drain()["published"] == 0


def test_poison_event_is_set_aside(app):
    settle(app)
    item = fire(app)

    def broken(ev):
        raise ValueError("poison")
    for _ in range(MAX_ATTEMPTS):
        Outbox(app.store, broken).drain()
    assert app.store.get(item["pk"])["g2pk"] == "OUTBOX#dead" and Outbox(app.store, broken).drain()["failed"] == 0


def test_duplicate_events_notify_once(app):
    ev = fire(app, "ReservationExpiring", {"reservation_id": "R", "centre_id": "DC01"}, {"expires_at": "t", "created_by": OP})["event"]
    assert [app.handlers.handle(ev) for _ in range(3)] == ["handled", "duplicate", "duplicate"]
    # A crash after the effect but before the marker: the handler runs again and still notifies once.
    app.store.c.delete_item(TableName=app.store.table, Key={"pk": {"S": f"DONE#{ev['event_id']}"}, "sk": {"S": "META"}})
    assert app.handlers.handle(ev) == "handled"
    assert len(app.notifications.list(OP, 50, None)[0]) == 1


@pytest.fixture(scope="module")
def active(app):
    pid = mini_plan(app, 2, shelter="SH01")
    app.plans.approve(ctx(), pid)
    settle(app)
    return pid


def jobs_for(app, root):
    return [j for s in ("queued", "failed", "completed") for j in app.store.query_all(f"JOB#{s}", index="g2") if j["params"].get("root_id") == root]


def stop_jobs(app, root):
    for j in jobs_for(app, root):
        if j["status"] == "queued":
            app.jobs.cancel(ctx(), j["job_id"])


def drain(app):
    for _ in range(5):
        app.outbox.drain()


def test_demand_change_triggers_one_job_for_affected_plan_only(api, app, active):
    q = next(x for x in app.state.requests("SH01") if x["resource"] == "blankets")
    api(SH, "PATCH", f"/requests/{q['request_id']}", {"expected_version": q["version"], "requested_quantity": q["requested_quantity"] + 40}, expect=200)
    drain(app)
    j = jobs_for(app, active)
    assert len(j) == 1 and "SH01" in j[0]["params"]["reason"]
    ev = next(x["event"] for x in [app.store.get(f"OUTBOX#required-{j[0]['job_id']}")])
    assert ev["event_type"] == "ReallocationRequired"
    stop_jobs(app, active)
    n = len(jobs_for(app, active))
    q = next(x for x in app.state.requests("SH09") if x["resource"] == "blankets")                         # SH09 is not served by this plan
    app.shelters.change(ctx(), q["request_id"], q["version"], requested=q["requested_quantity"] + 40)
    drain(app)
    assert len(jobs_for(app, active)) == n


def test_small_change_does_not_replan(app, active):
    stop_jobs(app, active)
    n, q = len(jobs_for(app, active)), next(x for x in app.state.requests("SH01") if x["resource"] == "blankets")
    app.shelters.change(ctx(), q["request_id"], q["version"], requested=q["requested_quantity"] + 1)
    drain(app)
    assert len(jobs_for(app, active)) == n


@pytest.mark.parametrize("type_,entities,data", [
    ("VolunteerCancelled", {"assignment_id": "a", "volunteer_id": "V002", "root_id": "r"}, {"scope": "all_remaining", "reason": "ill", "loads": 2}),
    ("ColdWaveForecastUpdated", {"scope": "city"}, {"demand_factor": 1.6}), ("RoadClosed", {"scope": "road"}, {"osm_way_ids": [1]}),
    ("InventoryUpdated", {"centre_id": "DC01"}, {"resource": "blankets", "action": "report_loss", "available_change": 0, "shortfall": 9})])
def test_other_triggers(app, active, type_, entities, data):
    stop_jobs(app, active)
    n = len([j for j in app.store.query_all("JOB#queued", index="g2")])
    ev = fire(app, type_, entities, data)["event"]
    app.handlers.handle(ev)
    queued = list(app.store.query_all("JOB#queued", index="g2"))
    assert len(queued) == n + 1
    app.store.c.delete_item(TableName=app.store.table, Key={"pk": {"S": f"DONE#{ev['event_id']}"}, "sk": {"S": "META"}})
    app.handlers.handle(ev)
    assert len(list(app.store.query_all("JOB#queued", index="g2"))) == n + 1                              # redelivery adds nothing
    drain(app)
    stop_jobs(app, active)


# ------------------------------------------------------------------ AWS adapters, on moto's in-process fakes (not AWS)
@pytest.fixture
def aws(monkeypatch):
    from moto import mock_aws
    for k in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
        monkeypatch.setenv(k, "testing")
    with mock_aws():
        yield


def test_eventbridge_to_sqs_message_shape(app, aws):
    """The message a worker receives has the shape workers/aws.py expects."""
    import boto3
    ev, q = boto3.client("events", "ap-south-1"), boto3.client("sqs", "ap-south-1")
    ev.create_event_bus(Name="b")
    url = q.create_queue(QueueName="q")["QueueUrl"]
    arn = q.get_queue_attributes(QueueUrl=url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    ev.put_rule(Name="r", EventBusName="b", EventPattern=json.dumps({"source": ["wintergrid"]}))
    ev.put_targets(Rule="r", EventBusName="b", Targets=[{"Id": "1", "Arn": arn}])
    e = fire(app)["event"]
    eventbridge_sender("b", ev)(e)
    assert json.loads(q.receive_message(QueueUrl=url)["Messages"][0]["Body"])["detail"] == e


def test_partial_eventbridge_failure_is_an_error():
    class C2:
        def put_events(self, **_):
            return {"FailedEntryCount": 1, "Entries": [{"ErrorCode": "ThrottlingException"}]}
    with pytest.raises(RuntimeError, match="Throttling"):
        eventbridge_sender("b", C2())({"event_type": "x"})


def test_lambda_handlers(app, monkeypatch):
    from backend.app.repositories.store import to_item
    from backend.app.workers import aws as W
    monkeypatch.setattr(W, "app", lambda: app)
    good, bad = fire(app)["event"], {"event_type": "Nope"}
    r = W.events({"Records": [{"messageId": "1", "body": json.dumps({"detail": good})}, {"messageId": "2", "body": json.dumps({"detail": bad})}]}, None)
    assert r == {"batchItemFailures": [{"itemIdentifier": "2"}]}                                           # only the bad message is retried
    item = fire(app)
    W.publisher({"Records": [{"dynamodb": {"NewImage": to_item(item)}}]}, None)
    assert "published_at" in app.store.get(item["pk"])
    out = W.sweeper({}, None)
    assert out["outbox"]["failed"] == 0


def test_s3_blobs_and_sns(app, aws):
    import boto3
    from backend.app.repositories.blobs import S3Blobs
    from backend.app.services.notifications import Notifications
    c = boto3.client("s3", "ap-south-1")
    c.create_bucket(Bucket="docs-bucket", CreateBucketConfiguration={"LocationConstraint": "ap-south-1"})
    b = S3Blobs("docs-bucket", "ap-south-1")
    b.put("plans/x.json", {"a": [1, 2.5]})
    assert b.get("plans/x.json") == {"a": [1, 2.5]} and "X-Amz" in b.url("plans/x.json")
    sent = []
    ev = {"event_id": "e1", "timestamp": "2026-01-01T00:00:00Z", "correlation_id": "c"}
    n = Notifications(app.store, lambda s, m: sent.append(s))
    for _ in range(2):
        n.push([C], ev, "plan_failed", "T", "B")
        n.push([C], ev, "delivery_status", "T", "B")                                                      # routine messages stay in the app
    assert sent == ["WinterGrid: T"]


def test_local_mode_never_sends_outside(app):
    assert app.notifications.publish is None and app.cfg.sns_topic == "" and app.cfg.event_bus == ""


def test_blob_keys_cannot_escape(app):
    with pytest.raises(ValueError):
        app.blobs.get("../../etc/passwd")


def test_shelter_manager_learns_whether_a_revision_was_requested(app, active):
    stop_jobs(app, active)
    for sid, text in (("SH01", "revised plan was requested"), ("SH12", "No active plan")):
        q = next(x for x in app.state.requests(sid) if x["resource"] == "blankets")
        app.shelters.change(ctx(), q["request_id"], q["version"], requested=q["requested_quantity"] + 60)
        drain(app)
        n = app.notifications.list(f"dev-shelter-{sid}", 10, None)[0]
        assert n[0]["type"] == "request_recorded" and text in n[0]["body"]
    stop_jobs(app, active)


def test_stream_image_with_untyped_empty_map():
    from backend.app.repositories.store import from_item
    from backend.app.workers.aws import _typed
    image = {"pk": {"S": "OUTBOX#1"}, "data": {}, "x": {"M": {"y": {}, "l": {"L": [{}, {"N": "1"}]}, "e": {"L": []}, "z": {"NULL": True}, "b": {"BOOL": False}}}}
    assert from_item(_typed(image)) == {"pk": "OUTBOX#1", "data": {}, "x": {"y": {}, "l": [{}, 1], "e": [], "z": None, "b": False}}
