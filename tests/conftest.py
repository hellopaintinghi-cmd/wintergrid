"""Shared fixtures for the backend tests. Parts 1-4 tests do not use them.

Transactions run on DynamoDB Local, not on mocks. Every module gets its own freshly seeded table.
"""
import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))


@pytest.fixture(scope="session")
def ddb():
    import local_stack as L
    port = L.free_port()
    p = L.start(port)
    yield port
    p.terminate()
    p.wait(10)


class Client:
    def __init__(self, app):
        from fastapi.testclient import TestClient
        from backend.app.dependencies import get_app
        from backend.app.main import create_api
        self.app = app
        api = create_api(app.cfg)
        api.dependency_overrides[get_app] = lambda: app
        self.http = TestClient(api, raise_server_exceptions=False)

    def token(self, user, **kw):
        from backend.app.auth.tokens import dev_token
        return dev_token(self.app.cfg, user, kw.pop("role", None) or self.app.store.get(f"USER#{user}", "PROFILE")["role"], **kw)

    def __call__(self, user, method, path, body=None, key=None, expect=None, token=None):
        h = {"Authorization": f"Bearer {token or self.token(user)}"} if user or token else {}
        if key:
            h["Idempotency-Key"] = key
        r = self.http.request(method, "/api/v1" + path, json=body, headers=h)
        if expect:
            assert r.status_code == expect, f"{method} {path}: {r.status_code} {r.text[:500]}"
        return r


@pytest.fixture(scope="module")
def app(ddb, tmp_path_factory):
    from backend.app.config import Settings
    from backend.app.container import App
    from backend.app.seed import seed
    d = tmp_path_factory.mktemp("backend")
    a = App(Settings(env="test", auth_mode="dev", table=f"t-{uuid.uuid4().hex[:12]}", dynamodb_endpoint=f"http://127.0.0.1:{ddb}", blob_dir=str(d / "blobs"), dev_secret_file=str(d / "secret"),
                     cors_origins=("http://localhost:5173",), rate_per_minute=0, bucket="", event_bus="", sns_topic=""))
    a.store.create_table()
    seed(a)
    yield a
    a.store.drop_table()


@pytest.fixture(scope="module")
def api(app):
    return Client(app)


C, OP, SH = "dev-coordinator-1", "dev-operator-DC01", "dev-shelter-SH01"


def ctx(role="coordinator", sub=C, **kw):
    from backend.app.services.core import Ctx
    return Ctx(sub, role, **kw)


def ledger(app, centre="DC01", resource="blankets"):
    return app.store.get(f"CENTRE#{centre}", f"INV#{resource}")


def all_conserved(app):
    from backend.app.services.inventory import conserved
    inv = app.state.inventory([c["centre_id"] for c in app.state.all("CENTRE")])
    return all(conserved(i) for by in inv.values() for i in by.values())


def settle(app):
    from backend.app.workers.local import settle as s
    s(app)


_n = iter(range(1, 10_000))


def mini_plan(app, loads=3, centres=("DC01",), qty=5, shelter="SH01", volunteer="V002", **item):
    """A small pending plan written directly, so workflow tests need no solver."""
    from backend.app.repositories.store import Tx
    from backend.app.services.optimization import Optimization
    from backend.app.services.plans import plan_item
    pid, zone = f"PLN-t{next(_n):05d}", app.state.one("SHELTER", shelter)["zone_id"]
    new = [{"shipment_id": f"S{i:04d}", "centre_id": centres[i % len(centres)], "destination_id": shelter, "destination_kind": "shelter", "zone_id": zone, "items": {"blankets": qty}, "load_units": float(qty),
            "priority": "normal", "volunteer_id": volunteer, "vehicle": "car", "day": 1, "pickup_min": 480 + 30 * i, "delivery_min": 500 + 30 * i, "direct_road_km": 1.0, "capacity": 60.0} for i in range(loads)]
    app.blobs.put(f"plans/{pid}/changes.json", {"new": new, "cancel": [], "modify": [], "destinations": [shelter], "basis": {"outstanding": Optimization._basis(app.state.load()), "delivered": {}, "read_at": ""}})
    Tx(app.store).put(plan_item(pid, "optimization", pid, 1, C, horizon_hours=24, plan_start_date="2026-01-13", strategy="balanced", blob_prefix=f"plans/{pid}/", changes_key=f"plans/{pid}/changes.json",
                                summary={"total_unmet": 0, "coverage": 1.0, "critical_zone_resource_pairs": 0}, **item)).commit()
    return pid
