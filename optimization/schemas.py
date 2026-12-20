"""Validated planning inputs (Pydantic). Plans are plain JSON-serialisable dictionaries/dataclasses."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .common import RESOURCES

Qty = dict[str, int]


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _check_resources(d: dict, where: str) -> None:
    for r, q in d.items():
        if r not in RESOURCES:
            raise ValueError(f"unknown resource {r!r} in {where}; supported {RESOURCES}")
        if q < 0:
            raise ValueError(f"negative quantity {q} for {r} in {where}")


class Centre(_M):
    centre_id: str
    zone_id: Optional[str] = None
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    stock: Qty
    reserved: Qty = {}                      # committed elsewhere: unavailable to this plan
    incoming: Qty = {}                      # CONFIRMED incoming, available within the window
    emergency_reserve: Qty = {}             # held back by policy, still reported as stock
    open_min: int = 480
    close_min: int = 1200
    vehicle_count: int = 0
    vehicle_capacity_units: float = 0       # all vehicles together

    @model_validator(mode="after")
    def _v(self):
        for n in ("stock", "reserved", "incoming", "emergency_reserve"):
            _check_resources(getattr(self, n), f"{self.centre_id}.{n}")
        for r in RESOURCES:
            if self.reserved.get(r, 0) > self.stock.get(r, 0) + self.incoming.get(r, 0):
                raise ValueError(f"{self.centre_id}: reserved {r} exceeds stock")
        return self

    def available(self, r: str) -> int:
        return max(0, self.stock.get(r, 0) + self.incoming.get(r, 0) - self.reserved.get(r, 0)
                   - self.emergency_reserve.get(r, 0))


class Destination(_M):
    destination_id: str
    kind: Literal["shelter", "community_point"]
    zone_id: str
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    need: Qty                               # outstanding requirement over the window
    verified_request: Qty = {}
    storage_units: float = Field(ge=0)
    open_min: int = 480
    close_min: int = 1200                   # close < open means overnight opening

    @model_validator(mode="after")
    def _v(self):
        _check_resources(self.need, f"{self.destination_id}.need")
        _check_resources(self.verified_request, f"{self.destination_id}.verified_request")
        return self


class Volunteer(_M):
    volunteer_id: str
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    status: Literal["available", "assigned", "inactive", "cancelled"] = "available"
    availability: Literal["weekdays", "weekends", "evenings", "flexible"] = "flexible"
    hours_in_window: float = Field(ge=0)
    vehicle_type: Literal["none", "bicycle", "two_wheeler", "car", "van"] = "none"
    capacity_units: float = Field(ge=0)


class Zone(_M):
    zone_id: str
    zone_name: str
    wvi: float = Field(ge=0, le=100)
    wvi_lower: Optional[float] = None
    wvi_upper: Optional[float] = None
    priority_population: float = Field(ge=0)
    demand: dict[str, dict[str, float]]     # resource -> lower/central/upper window demand (beds = peak)
    beds_needed: int = Field(default=0, ge=0)


class ShelterBeds(_M):
    shelter_id: str
    zone_id: str
    capacity: int = Field(ge=0)
    occupied: int = Field(default=0, ge=0)


class PlanningSnapshot(_M):
    snapshot_id: str = ""
    issuance_timestamp: str
    plan_start_date: str
    horizon_hours: Literal[24, 48, 72]
    demand_mode: Literal["expected", "conservative", "custom"]
    demand_source: Literal["forecast", "requests", "max"] = "max"
    scenario_id: str = "baseline"
    forecast_version: Optional[str] = None
    wvi_version: Optional[str] = None
    centres: list[Centre]
    destinations: list[Destination]
    volunteers: list[Volunteer]
    zones: list[Zone]
    shelter_beds: list[ShelterBeds] = []
    closed_ways: list[int] = []
    provenance: dict = {}
    warnings: list[str] = []

    @model_validator(mode="after")
    def _v(self):
        zs = {z.zone_id for z in self.zones}
        for name, ids in [("centre", [c.centre_id for c in self.centres]),
                          ("destination", [d.destination_id for d in self.destinations]),
                          ("volunteer", [v.volunteer_id for v in self.volunteers]), ("zone", [z.zone_id for z in self.zones])]:
            if len(ids) != len(set(ids)):
                raise ValueError(f"duplicate {name} ids")
        for d in self.destinations:
            if d.zone_id not in zs:
                raise ValueError(f"{d.destination_id}: unknown zone {d.zone_id}")
        return self

    @property
    def days(self) -> int:
        return self.horizon_hours // 24

    def seal(self) -> "PlanningSnapshot":
        """Deterministic content-based id."""
        from .common import stable_hash
        body = self.model_dump(exclude={"snapshot_id"})
        self.snapshot_id = "SNAP-" + stable_hash(body, 12)
        return self


class ReallocationEvent(_M):
    type: Literal["volunteer_cancelled", "centre_inventory_loss", "donation_to_centre", "donation_to_shelter",
                  "shelter_request_increase", "shelter_request_decrease", "shelter_full", "road_closed", "demand_surge", "operational_refresh"]
    at: str = "D1 00:00"                                  # plan clock, e.g. "D1 14:00"
    volunteer_id: Optional[str] = None
    volunteer_ids: list[str] = []
    centre_id: Optional[str] = None
    destination_id: Optional[str] = None
    quantities: Qty = {}
    osm_way_ids: list[int] = []
    demand_factor: float = Field(default=1.0, gt=0, le=5)

    @model_validator(mode="after")
    def _v(self):
        _check_resources(self.quantities, "event.quantities")
        need = {"volunteer_cancelled": bool(self.volunteer_id or self.volunteer_ids),
                "centre_inventory_loss": bool(self.centre_id and self.quantities),
                "donation_to_centre": bool(self.centre_id and self.quantities),
                "donation_to_shelter": bool(self.destination_id and self.quantities),
                "shelter_request_increase": bool(self.destination_id and self.quantities),
                "shelter_request_decrease": bool(self.destination_id and self.quantities),
                "shelter_full": bool(self.destination_id), "road_closed": bool(self.osm_way_ids),
                "demand_surge": self.demand_factor != 1.0, "operational_refresh": True}
        if not need[self.type]:
            raise ValueError(f"event {self.type!r} is missing its required fields")
        return self
