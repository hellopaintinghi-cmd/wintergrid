import pytest
from conftest import C, OP, all_conserved, ctx, ledger, settle

from backend.app.errors import InsufficientStock, VersionConflict
from backend.app.repositories.store import Tx
from backend.app.services import inventory as INV
from backend.app.services.core import in_minutes


def adjust(api, action, n, **kw):
    return api(OP, "PATCH", "/centres/DC01/inventory", {"resource": "blankets", "action": action, "quantity": n, "reason": "test", **kw})


def test_donation_received_and_incoming(api, app):
    a = ledger(app)
    api(OP, "POST", "/centres/DC01/donations", {"items": {"blankets": 10}}, expect=201)
    api(OP, "POST", "/centres/DC01/donations", {"items": {"blankets": 7}, "status": "incoming"}, expect=201)
    b = ledger(app)
    assert (b["available"] - a["available"], b["incoming"] - a["incoming"], b["received_total"] - a["received_total"]) == (10, 7, 10)
    assert adjust(api, "receive_incoming", 7).status_code == 200 and ledger(app)["available"] == a["available"] + 17
    assert all_conserved(app)


def test_duplicate_donation_counts_once(api, app):
    a = ledger(app)["available"]
    for rep in (False, True, True):
        assert api(OP, "POST", "/centres/DC01/donations", {"items": {"blankets": 3}}, key="donation-001").json()["replayed"] is rep
    assert ledger(app)["available"] == a + 3


def test_damage_restore_write_off(api, app):
    a = ledger(app)
    assert adjust(api, "damage", 5).status_code == adjust(api, "restore", 2).status_code == adjust(api, "write_off", 3).status_code == 200
    b = ledger(app)
    assert (b["available"], b["unavailable"], b["written_off"]) == (a["available"] - 3, a["unavailable"], a["written_off"] + 3) and INV.conserved(b)


def test_never_negative(api, app):
    a = ledger(app)
    assert adjust(api, "damage", a["available"] + 1).json()["error"]["code"] == "INSUFFICIENT_STOCK"
    assert adjust(api, "write_off", a["unavailable"] + 1).status_code == 409
    assert ledger(app) == a


def test_optimistic_version(api, app):
    v = ledger(app)["version"]
    assert adjust(api, "count_up", 1, expected_version=v).status_code == 200
    assert adjust(api, "count_up", 1, expected_version=v).json()["error"]["code"] == "VERSION_CONFLICT"


@pytest.mark.parametrize("body", [{"blankets": 0}, {"blankets": -5}, {"blankets": 1.5}, {"blankets": "7"}, {}, {"gold": 1}, {"blankets": 10 ** 9}])
def test_bad_quantities(api, body):
    api(OP, "POST", "/centres/DC01/donations", {"items": body}, expect=422)


def test_unbalanced_change_is_a_programming_error(app):
    with pytest.raises(ValueError, match="unbalanced"):
        INV.move(Tx(app.store), ctx(), "DC01", "blankets", {"available": 5})


def test_transaction_is_all_or_nothing(app):
    a, f = ledger(app), ledger(app, resource="food_packages")
    with pytest.raises(InsufficientStock):
        app.reservations.create(ctx(), "DC01", {"blankets": 1, "food_packages": f["available"] + 1}, "atomic-key-1")
    assert ledger(app) == a and ledger(app, resource="food_packages") == f


def test_reservation_expiry_releases_once(app):
    a = ledger(app)
    r, _ = app.reservations.create(ctx(), "DC01", {"blankets": 4}, "expiry-key-1")
    assert app.reservations.expire(app.reservations.get(r["reservation_id"])) is False            # not due yet
    Tx(app.store).update(f"RESERVATION#{r['reservation_id']}", set={"expires_at": in_minutes(-1), "g2sk": in_minutes(-1)}).commit()
    assert app.reservations.sweep()["expired"] == 1 and app.reservations.sweep()["expired"] == 0
    b = ledger(app)
    assert (b["available"], b["reserved"]) == (a["available"], a["reserved"]) and app.reservations.get(r["reservation_id"])["status"] == "expired"
    settle(app)
    assert "reservation_expired" in [n["type"] for n in app.notifications.list(C, 50, None)[0]]


def test_expiry_warning_once(app):
    app.reservations.create(ctx(), "DC01", {"blankets": 1}, "warn-key-01", ttl_min=5)
    assert [app.reservations.sweep()["warned"] for _ in range(2)] == [1, 0]


def test_changes_are_audited(api, app):
    adjust(api, "count_up", 2)
    e = api(C, "GET", "/audit?entity=centre&entity_id=DC01").json()["items"][0]
    assert (e["action"], e["actor"], e["details"]["reason"]) == ("inventory_count_up", OP, "test")


def test_loss_of_promised_stock_is_settled_later(api, app):
    """Goods that are gone but promised become a pending loss and are written off from the next free units."""
    pk = "/centres/DC03"
    free = ledger(app, "DC03")["available"]
    app.reservations.create(ctx(), "DC03", {"blankets": free - 10}, "loss-key-01")
    r = api(C, "PATCH", pk + "/inventory", {"resource": "blankets", "action": "report_loss", "quantity": 25, "reason": "flood"}, expect=200).json()
    assert r["delta"] == {"available": -10, "written_off": 10, "pending_loss": 15}
    api(C, "POST", pk + "/donations", {"items": {"blankets": 20}}, expect=201)
    assert app.settle_losses() == 15
    i = ledger(app, "DC03")
    assert (i["available"], i["pending_loss"], i["written_off"]) == (5, 0, 25) and INV.conserved(i)


def test_version_error_type(app):
    with pytest.raises(VersionConflict):
        app.inventory.adjust(ctx(), "DC01", "blankets", "count_up", 1, 99999, "x", None)
