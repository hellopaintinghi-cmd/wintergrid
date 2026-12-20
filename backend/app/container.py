"""Wires services once per process."""
from __future__ import annotations

from functools import lru_cache

from .ai import provider as ai_provider
from .ai.agent import Copilot
from .auth.tokens import Verifier
from .config import Settings
from .events.handlers import Handlers
from .events.outbox import Outbox, eventbridge_sender
from .repositories.blobs import LocalBlobs, S3Blobs
from .repositories.store import Store
from .services.assignments import Assignments
from .services.intelligence import Intelligence
from .services.inventory import Inventory
from .services.jobs import Jobs
from .services.notifications import Notifications
from .services.optimization import Optimization
from .services.plans import Plans
from .services.reservations import Reservations
from .services.shelters import Shelters
from .services.state import State


@lru_cache(1)
def _intelligence() -> Intelligence:
    return Intelligence()


class App:
    def __init__(self, cfg: Settings | None = None):
        import boto3
        self.cfg = cfg = cfg or Settings()
        self.verifier = Verifier(cfg)
        self.store = Store(cfg.table, cfg.region, cfg.dynamodb_endpoint)
        self.blobs = S3Blobs(cfg.bucket, cfg.region) if cfg.bucket else LocalBlobs(cfg.blob_dir)
        self.state = State(self.store, cfg.resources)
        self.intelligence = _intelligence()
        sns = boto3.client("sns", region_name=cfg.region) if cfg.sns_topic else None
        self.notifications = Notifications(self.store, (lambda sub, msg: sns.publish(TopicArn=cfg.sns_topic, Subject=sub, Message=msg)) if sns else None)
        self.inventory = Inventory(self.store, cfg.resources)
        self.reservations = Reservations(self.store, self.inventory, cfg.reservation_ttl_min)
        self.assignments = Assignments(self.store, self.state, self.reservations, {"blankets": 1.0, "food_packages": 0.5, "warm_clothing": 0.5})
        self.shelters = Shelters(self.store, self.state, cfg.resources)
        self.plans = Plans(self.store, self.blobs, self.state, cfg)
        self.jobs = Jobs(self.store, cfg)
        self.optimization = Optimization(self.store, self.blobs, self.state, self.intelligence, self.plans, self.jobs)
        self.copilot = Copilot(self, ai_provider.from_settings(cfg))
        self.handlers = Handlers(self)
        self.outbox = Outbox(self.store, eventbridge_sender(cfg.event_bus, boto3.client("events", region_name=cfg.region)) if cfg.event_bus else self._local_send)

    def _local_send(self, ev: dict) -> None:
        """Local stand-in for EventBridge: call the same handlers directly. Jobs are picked up by the worker loop."""
        if ev["event_type"] != "OptimizationRequested":
            self.handlers.handle(ev)

    def settle_losses(self) -> int:
        return self.inventory.settle_losses(self.state.inventory([c["centre_id"] for c in self.state.all("CENTRE")]))
