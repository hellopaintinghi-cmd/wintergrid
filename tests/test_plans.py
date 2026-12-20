"""Reservation workflow of plans: staleness, batches, crashes, compensation."""
import pytest
from conftest import C, OP, all_conserved, ctx, ledger, mini_plan, settle

from backend.app.errors import Conflict


class Crash(Exception):
    pass


def statuses(app, pid):
    return {a["status"] for a in app.state.assignments(pid)}


def crash_at(app, stage):
    def f(s):
        if s == stage:
            raise Crash(stage)
    app.plans.fault = f


@pytest.fixture(autouse=True)
def no_fault(app):
    yield
    app.plans.fault = None


def test_approval_reserves_everything_once(api, app):
    pid, a = mini_plan(app, 4, ("DC01", "DC02")), ledger(app)
    assert ledger(app) == a                                                  # a proposal touches nothing
    assert api(C, "POST", f"/plans/{pid}/approve", expect=200).json()["status"] == "approved"
    api(C, "POST", f"/plans/{pid}/approve", expect=200)
    assert ledger(app)["reserved"] == a["reserved"] + 10 and statuses(app, pid) == {"available"}


def test_large_plan_uses_several_transactions(app):
    pid = mini_plan(app, 130, ("DC01",), qty=1)
    assert app.plans.approve(ctx(), pid)["batches"] == 3 and len(app.state.assignments(pid)) == 130 and all_conserved(app)


def test_stale_stock_blocks_approval(api, app):
    pid = mini_plan(app, 1, ("DC04",), qty=ledger(app, "DC04")["available"])
    app.inventory.adjust(ctx(), "DC04", "blankets", "damage", 1, None, "x", None)
    e = api(C, "POST", f"/plans/{pid}/approve", expect=409).json()["error"]
    assert e["code"] == "PLAN_STALE" and "DC04" in e["details"]["reasons"][0] and app.plans.get(pid)["status"] == "pending_approval"


def test_changed_need_blocks_approval(api, app):
    pid = mini_plan(app, 1, shelter="SH05")
    q = next(x for x in app.state.requests("SH05") if x["resource"] == "blankets")
    app.shelters.change(ctx(), q["request_id"], q["version"], requested=q["requested_quantity"] + 200)
    assert "SH05" in str(api(C, "POST", f"/plans/{pid}/approve", expect=409).json()["error"]["details"]["reasons"])


def test_hypothetical_plan_needs_acknowledgement(api, app):
    pid = mini_plan(app, 1, hypothetical=True)
    assert api(C, "POST", f"/plans/{pid}/approve", expect=409).json()["error"]["code"] == "HYPOTHETICAL_PLAN"
    api(C, "POST", f"/plans/{pid}/approve", {"acknowledge_hypothetical": True}, expect=200)


def test_reject(api, app):
    pid = mini_plan(app, 1)
    api(C, "POST", f"/plans/{pid}/reject", {"reason": "too far"}, expect=200)
    assert api(C, "POST", f"/plans/{pid}/approve", expect=409).json()["error"]["code"] == "INVALID_TRANSITION"
    api(OP, "POST", f"/plans/{pid}/approve", expect=403)


def test_conflict_in_second_batch_undoes_the_first(api, app):
    """Stock at DC07 disappears between the check and its batch."""
    pid, a, b = mini_plan(app, 4, ("DC06", "DC07"), qty=20), ledger(app, "DC06"), ledger(app, "DC07")

    def steal(stage):
        if stage == "batch:1":
            app.reservations.create(ctx(), "DC07", {"blankets": b["available"] - 10}, "thief-key-01")
    app.plans.fault = steal
    assert api(C, "POST", f"/plans/{pid}/approve", expect=409).json()["error"]["code"] == "PLAN_RESERVATION_FAILED"
    assert app.plans.get(pid)["status"] == "failed" and statuses(app, pid) == {"cancelled"}
    i = ledger(app, "DC06")
    assert (i["available"], i["reserved"]) == (a["available"], a["reserved"]) and all_conserved(app)
    settle(app)
    assert "plan_failed" in [n["type"] for n in app.notifications.list(C, 50, None)[0]]


def test_crash_between_batches_is_resumed(app):
    pid = mini_plan(app, 4, ("DC08", "DC09"))
    crash_at(app, "batch:1")
    with pytest.raises(Crash):
        app.plans.approve(ctx(), pid)
    p = app.plans.get(pid)
    assert p["status"] == "reserving" and statuses(app, pid) == {"proposed"}              # never shown as approved, nothing claimable
    assert app.plans.recover()["resumed"] == 0                                           # too recent: the approver may still be working
    app.plans.fault = None
    assert app.plans.recover(older_than_s=0)["resumed"] == 1
    assert app.plans.get(pid)["status"] == "approved" and statuses(app, pid) == {"available"} and ledger(app, "DC08")["reserved"] == 10
    assert app.plans.recover(older_than_s=0) == {"resumed": 0, "compensated": 0, "activated": 0}


def test_crash_before_activation_is_resumed(app):
    pid = mini_plan(app, 2)
    crash_at(app, "activate")
    with pytest.raises(Crash):
        app.plans.approve(ctx(), pid)
    assert statuses(app, pid) == {"proposed"}
    app.plans.fault = None
    assert app.plans.recover(older_than_s=0)["activated"] == 2 and statuses(app, pid) == {"available"}


def test_crash_during_compensation_is_resumed(app, monkeypatch):
    pid, a = mini_plan(app, 4, ("DC10", "DC11"), qty=3), ledger(app, "DC10")
    crash_at(app, "batch:1")
    with pytest.raises(Crash):
        app.plans.approve(ctx(), pid)
    app.plans.fault = None
    with monkeypatch.context() as m:
        m.setattr(app.plans, "_undo", lambda *x: (_ for _ in ()).throw(Crash()))
        with pytest.raises(Crash):
            app.plans.compensate(ctx(), pid, Conflict("test"))
    assert app.plans.get(pid)["status"] == "compensating"
    assert app.plans.recover(older_than_s=0)["compensated"] == 1
    i = ledger(app, "DC10")
    assert app.plans.get(pid)["status"] == "failed" and (i["available"], i["reserved"]) == (a["available"], a["reserved"])


def test_plan_completes_when_every_load_has_ended(api, app):
    pid = mini_plan(app, 2)
    app.plans.approve(ctx(), pid)
    for a in app.state.assignments(pid):
        app.assignments.cancel(ctx(), a["assignment_id"], reason="done")
    settle(app)
    assert app.plans.get(pid)["status"] == "completed" and pid not in [r["root_id"] for r in app.state.active_roots()]
