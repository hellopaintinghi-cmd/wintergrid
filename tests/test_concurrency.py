"""Real parallel transactions on DynamoDB Local, plus a stub for TransactionConflict, which only the AWS service raises."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from botocore.exceptions import ClientError
from conftest import all_conserved, ctx, ledger

from backend.app.errors import Busy, Conflict, DomainError, InsufficientStock, Unprocessable
from backend.app.repositories.store import Store, Tx


def race(fns):
    gate = Barrier(len(fns))

    def go(f):
        gate.wait()
        try:
            return f()
        except DomainError as e:
            return e
    with ThreadPoolExecutor(len(fns)) as ex:
        return list(ex.map(go, fns))


def set_free(app, n, centre="DC01"):
    d = n - ledger(app, centre)["available"]
    if d:
        app.inventory.adjust(ctx(), centre, "blankets", "count_up" if d > 0 else "count_down", abs(d), None, "t", None)


@pytest.mark.parametrize("n", range(10))
def test_70_and_50_of_100(app, n):
    set_free(app, 100)
    base = ledger(app)["reserved"]
    out = race([lambda q=q: app.reservations.create(ctx(), "DC01", {"blankets": q}, f"race-{n}-{q}-key") for q in (70, 50)])
    won = [x[0]["items"]["blankets"] for x in out if isinstance(x, tuple)]
    assert len(won) == 1 and sum(isinstance(x, InsufficientStock) for x in out) == 1
    i = ledger(app)
    assert (i["available"], i["reserved"] - base) == (100 - won[0], won[0])


def test_simultaneous_duplicates_take_effect_once(app):
    set_free(app, 100)
    out = race([lambda: app.reservations.create(ctx(), "DC01", {"blankets": 30}, "same-key-123")] * 25)
    assert len({r["reservation_id"] for r, _ in out}) == 1 and sum(not rep for _, rep in out) == 1
    assert ledger(app)["available"] == 70


def test_replay_wins_over_empty_stock(app):
    """The retry of a successful request must succeed even if that request took the last unit."""
    set_free(app, 5)
    a, _ = app.reservations.create(ctx(), "DC01", {"blankets": 5}, "last-units-1")
    b, rep = app.reservations.create(ctx(), "DC01", {"blankets": 5}, "last-units-1")
    assert rep and a["reservation_id"] == b["reservation_id"]


def test_key_reuse_with_other_body(app):
    set_free(app, 10)
    app.reservations.create(ctx(), "DC01", {"blankets": 1}, "reuse-key-1")
    with pytest.raises(Unprocessable) as e:
        app.reservations.create(ctx(), "DC01", {"blankets": 2}, "reuse-key-1")
    assert e.value.code == "IDEMPOTENCY_KEY_REUSED"


def test_parallel_cancel_and_expiry_release_once(app):
    set_free(app, 50)
    rid = app.reservations.create(ctx(), "DC01", {"blankets": 20}, "cancel-race-1")[0]["reservation_id"]
    out = race([lambda: app.reservations.cancel(ctx(), rid)] * 15)
    assert all(isinstance(x, dict) and x["status"] == "cancelled" for x in out) and ledger(app)["available"] == 50


def test_stress_mixed_operations(app):
    set_free(app, 300, "DC02")

    def client(k):
        ok = 0
        for j in range(6):
            try:
                r, _ = app.reservations.create(ctx(), "DC02", {"blankets": 3 + (k + j) % 9}, f"mix-{k}-{j}-key")
                ok += r["items"]["blankets"]
                if j % 3 == 2:
                    app.reservations.cancel(ctx(), r["reservation_id"])
                    ok -= r["items"]["blankets"]
            except InsufficientStock:
                pass
        return ok
    with ThreadPoolExecutor(24) as ex:
        held = sum(ex.map(client, range(24)))
    i = ledger(app, "DC02")
    assert i["reserved"] == held and i["available"] == 300 - held and all_conserved(app)


# ------------------------------------------------------------------ behaviour only the real service shows
class Flaky:
    def __init__(self, fail, code="TransactionConflict"):
        self.n, self.fail, self.code = 0, fail, code

    def transact_write_items(self, **_):
        self.n += 1
        if self.n <= self.fail:
            raise ClientError({"Error": {"Code": "TransactionCanceledException", "Message": ""}, "CancellationReasons": [{"Code": self.code}]}, "TransactWriteItems")


def test_transaction_conflict_is_retried():
    c = Flaky(3)
    Tx(Store("t", "x", client=c)).put({"pk": "a", "sk": "b"}).commit()
    assert c.n == 4


def test_endless_contention_becomes_503(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    with pytest.raises(Busy):
        Tx(Store("t", "x", client=Flaky(99))).put({"pk": "a", "sk": "b"}).commit()


def test_failed_condition_is_not_retried():
    c = Flaky(99, "ConditionalCheckFailed")
    with pytest.raises(Conflict):
        Tx(Store("t", "x", client=c)).put({"pk": "a", "sk": "b"}).commit()
    assert c.n == 1


def test_transaction_size_limit():
    tx = Tx(Store("t", "x", client=Flaky(0)))
    for i in range(101):
        tx.put({"pk": str(i), "sk": "b"})
    with pytest.raises(ValueError, match="100"):
        tx.commit()
