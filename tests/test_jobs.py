import pytest
from conftest import C, ctx, settle

from backend.app.errors import Unprocessable
from backend.app.repositories.store import Tx
from backend.app.services.core import in_minutes


def submit(app, key=None, kind="optimization"):
    return app.jobs.submit(ctx(), kind, {"x": 1}, key)[0]["job_id"]


@pytest.fixture
def runner(app, monkeypatch):
    """Replace the solver by a function given by the test."""
    def use(fn):
        monkeypatch.setitem(app.jobs.runners, "optimization", fn)
    return use


def test_lifecycle_and_stages(api, app, runner):
    runner(lambda j, stage: (stage("halfway", 50), {"plan_id": None, "explanation": "ok"})[1])
    j = submit(app)
    assert api(C, "GET", f"/optimization/jobs/{j}").json()["status"] == "queued"
    assert app.jobs.run(j) == "completed"
    d = api(C, "GET", f"/optimization/jobs/{j}").json()
    assert (d["status"], d["progress"], d["attempts"]) == ("completed", 100, 1) and [s["stage"] for s in d["stages"]] == ["halfway"]
    assert d["result"]["explanation"] == "ok"


def test_creation_returns_without_running(api):
    r = api(C, "POST", "/optimization/jobs", {"horizon": 24}, expect=202).json()
    assert r["status"] == "queued" and r["params"]["demand_source"] == "requests_and_forecast"
    assert api(C, "POST", f"/optimization/jobs/{r['job_id']}/cancel", expect=200).json()["status"] == "cancelled"


def test_duplicate_messages_run_once(app, runner):
    runs = []
    runner(lambda j, s: runs.append(1) or {})
    j = submit(app)
    assert [app.jobs.run(j) for _ in range(3)] == ["completed", "already_completed", "already_completed"] and len(runs) == 1


def test_duplicate_while_running(app, runner):
    seen = []
    j = submit(app)
    runner(lambda q, s: seen.append(app.jobs.run(j)) or {})
    assert app.jobs.run(j) == "completed" and seen == ["already_running"]


def test_same_key_one_job(app):
    assert submit(app, "job-key-0001") == submit(app, "job-key-0001")


def test_crash_is_retried_then_fails_without_stack_trace(api, app, runner):
    def boom(j, s):
        raise ZeroDivisionError("secret internal detail")
    runner(boom)
    j = submit(app)
    for _ in range(2):
        with pytest.raises(ZeroDivisionError):
            app.jobs.run(j)
    assert app.jobs.run(j) == "failed"
    d = api(C, "GET", f"/optimization/jobs/{j}").json()
    assert d["attempts"] == 3 and "secret" not in str(d) and d["error"]["code"] == "WORKER_ERROR"


def test_business_error_is_not_retried(app, runner):
    def bad(j, s):
        raise Unprocessable("nothing to plan")
    runner(bad)
    j = submit(app)
    assert app.jobs.run(j) == "failed" and app.jobs.get(j)["attempts"] == 1


def test_dead_worker_loses_its_lease(app, runner):
    runner(lambda j, s: {})
    j = submit(app)
    Tx(app.store).update(f"JOB#{j}", set={"status": "running", "g2pk": "JOB#running", "lease_until": in_minutes(-1)}, add={"attempts": 1}).commit()
    assert j in app.jobs.lost() and app.jobs.run(j) == "completed" and app.jobs.get(j)["attempts"] == 2


def test_worker_that_lost_its_lease_cannot_write(app, runner):
    """A slow first worker must not overwrite the second attempt."""
    from backend.app.errors import Conflict

    def slow(j, stage):
        Tx(app.store).update(f"JOB#{j['job_id']}", add={"attempts": 1}).commit()          # someone else took over
        return {}
    runner(slow)
    with pytest.raises(Conflict):
        app.jobs.run(submit(app))


def test_cooperative_cancel(app, runner):
    def work(j, stage):
        app.jobs.cancel(ctx(), j["job_id"])
        stage("next", 60)
        raise AssertionError("must stop at the stage")
    runner(work)
    j = submit(app)
    assert app.jobs.run(j) == "cancelled" and app.jobs.get(j)["status"] == "cancelled"


def test_worker_loop_and_notification(app, runner):
    runner(lambda j, s: {"plan_id": None})
    j = submit(app)
    runner(lambda j, s: (_ for _ in ()).throw(Unprocessable("no need")))
    settle(app)
    assert app.jobs.get(j)["status"] == "failed"
    assert "optimization_failed" in [n["type"] for n in app.notifications.list(C, 50, None)[0]]
