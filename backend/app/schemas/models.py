"""API contract. Requests reject unknown fields; responses document the fields the frontend may rely on."""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Generic, Literal, Optional, TypeVar

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints, model_validator

T = TypeVar("T")
Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)]
Qty = Annotated[int, Field(strict=True, ge=1, le=100_000)]
Items = Annotated[dict[str, Qty], Field(min_length=1, max_length=10, examples=[{"blankets": 70}])]
Date = Annotated[str, StringConstraints(pattern=r"^\d{4}-\d{2}-\d{2}$")]
Horizon = Annotated[Literal[24, 48, 72], BeforeValidator(lambda v: int(v) if v in ("24", "48", "72") else v)]      # query strings are text


class In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Out(BaseModel):
    model_config = ConfigDict(extra="allow")


# ------------------------------------------------------------------------------------------------ requests
class DonationIn(In):
    items: Items
    status: Literal["received", "incoming"] = "received"
    note: Text = ""


class InventoryPatch(In):
    resource: str = Field(max_length=40, examples=["blankets"])
    action: Literal["damage", "restore", "write_off", "receive_incoming", "cancel_incoming", "count_up", "count_down", "report_loss"]
    quantity: Qty
    expected_version: Optional[int] = Field(None, ge=1, description="Reject the change if the ledger moved since it was read")
    reason: Reason


class ReservationIn(In):
    centre_id: str = Field(max_length=20, examples=["DC01"])
    items: Items
    destination_shelter_id: Optional[str] = Field(None, max_length=20, description="Required for volunteers: creates a claimed delivery to this shelter")
    ttl_minutes: Optional[int] = Field(None, ge=1, le=1440)
    note: Text = ""


class ShelterPatch(In):
    capacity_beds: Optional[int] = Field(None, ge=0, le=5000)
    current_occupancy: Optional[int] = Field(None, ge=0, le=5000)
    operating_status: Optional[Literal["open", "full", "closed"]] = None
    expected_version: int = Field(ge=1)


class RequestIn(In):
    resource: str = Field(max_length=40, examples=["blankets"])
    quantity: Qty
    priority: Literal["low", "normal", "high", "critical"] = "normal"
    deadline: Optional[datetime] = None


class RequestPatch(In):
    expected_version: int = Field(ge=1)
    requested_quantity: Optional[Qty] = None
    received_elsewhere: Optional[Qty] = Field(None, description="Goods that reached the shelter outside WinterGrid")
    priority: Optional[Literal["low", "normal", "high", "critical"]] = None
    deadline: Optional[datetime] = None
    cancel: bool = False


class ScenarioIn(In):
    id: str = Field("custom", pattern=r"^[A-Za-z0-9_-]{1,40}$")
    temperature_delta_c: float = Field(0, ge=-15, le=10)
    wind_delta_kmh: float = Field(0, ge=-20, le=60)
    duration_days: float = Field(3, ge=1, le=14)
    vulnerable_population_factor: float = Field(1, ge=0.5, le=3)
    inventory_factor: float = Field(1, ge=0, le=3)
    shelter_capacity_factor: float = Field(1, ge=0, le=3)
    additional_inventory: dict[Literal["blankets", "food_packages", "warm_clothing"], Annotated[int, Field(ge=0, le=100_000)]] = Field({}, description="Hypothetical extra donations, spread over centres in proportion to their stock")

    def engine(self) -> dict:
        """The duration is always sent: its default here (3 days) differs from the engines' own default (1 day)."""
        return self.model_dump(exclude_defaults=True) | {"id": self.id, "duration_days": self.duration_days}


class ScenarioRequest(In):
    scenario: ScenarioIn
    issuance_date: Optional[Date] = None


class OptimizationIn(In):
    horizon: Horizon = 72
    strategy: Literal["balanced", "max_coverage", "vulnerability_priority", "equity_first"] = "balanced"
    demand_mode: Literal["expected", "conservative"] = Field("expected", description="conservative plans for the sum of daily P90 forecasts: deliberately pessimistic")
    demand_source: Literal["requests_and_forecast", "requests_only", "forecast_only"] = Field(
        "requests_and_forecast", description="How verified shelter requests and predicted zone demand are combined")
    weather: Literal["demo", "live"] = "demo"
    issuance_date: Optional[Date] = Field(None, description="Forecast date for weather=demo; default is the demo date")
    scenario: Optional[ScenarioIn] = Field(None, description="Hypothetical conditions; the plan then needs an explicit acknowledgement at approval")
    include_baselines: bool = True

    @model_validator(mode="after")
    def _one(self):
        if self.weather == "live" and (self.scenario or self.issuance_date):
            raise ValueError("live weather cannot be combined with a scenario or a past date")
        return self


class ApproveIn(In):
    acknowledge_hypothetical: bool = False
    note: Text = ""


class RejectIn(In):
    reason: Reason


class CodeIn(In):
    confirmation_code: Optional[str] = Field(None, pattern=r"^\d{6}$", description="Volunteers need the code from the centre (pickup) or shelter (delivery)")


class CancelIn(In):
    reason: Text = ""
    scope: Literal["assignment", "all_remaining"] = "assignment"


class FailIn(In):
    outcome: Literal["returned", "lost"]
    reason: Reason


class ReallocationIn(In):
    trigger: Literal["operational_refresh", "road_closed", "demand_surge"] = "operational_refresh"
    plan_id: Optional[str] = Field(None, max_length=60, description="Default: every active plan (one job per plan)")
    osm_way_ids: list[int] = Field([], max_length=200)
    demand_factor: Optional[float] = Field(None, gt=0, le=5)
    reason: Reason

    @model_validator(mode="after")
    def _args(self):
        if self.trigger == "road_closed" and not self.osm_way_ids:
            raise ValueError("road_closed needs osm_way_ids")
        if self.trigger == "demand_surge" and self.demand_factor is None:
            raise ValueError("demand_surge needs demand_factor")
        return self


class ForecastUpdateIn(In):
    source: Literal["live", "scenario"]
    scenario: Optional[ScenarioIn] = None

    @model_validator(mode="after")
    def _args(self):
        if (self.source == "scenario") != (self.scenario is not None):
            raise ValueError("give a scenario exactly when source is 'scenario'")
        return self


class VolunteerPatch(In):
    status: Literal["available", "unavailable"]


class DevTokenIn(In):
    user: str = Field(pattern=r"^dev-[A-Za-z0-9-]{1,40}$", examples=["dev-coordinator-1"])


class SandboxIn(In):
    blankets: int = Field(100, ge=1, le=1000)


# ------------------------------------------------------------------------------------------------ responses
class ErrorInfo(BaseModel):
    code: str = Field(examples=["INSUFFICIENT_STOCK"])
    message: str
    details: dict[str, Any] = {}
    correlation_id: str


class ErrorOut(BaseModel):
    error: ErrorInfo


class Page(BaseModel, Generic[T]):
    items: list[T]
    count: int
    next_cursor: Optional[str] = Field(None, description="Pass as ?cursor= for the next page; null on the last page")


class UserOut(Out):
    sub: str
    role: str
    org_id: str
    display_name: str
    centre_id: Optional[str] = None
    shelter_id: Optional[str] = None
    volunteer_id: Optional[str] = None


class CentreOut(Out):
    centre_id: str
    centre_name: str
    zone_id: str
    latitude: float
    longitude: float
    operating_hours: str
    data_type: str


class InventoryOut(Out):
    centre_id: str
    resource: str
    available: int
    reserved: Optional[int] = None
    in_transit: Optional[int] = None
    delivered: Optional[int] = None
    unavailable: Optional[int] = None
    written_off: Optional[int] = None
    incoming: Optional[int] = None
    pending_loss: Optional[int] = None
    total_stock: Optional[int] = None
    version: Optional[int] = None
    updated_at: str


class ReservationOut(Out):
    reservation_id: str
    centre_id: str
    items: dict[str, int]
    status: str
    expires_at: str
    assignment_id: Optional[str] = None
    replayed: bool = Field(False, description="True if this idempotency key had already been processed")


class RequestOut(Out):
    request_id: str
    shelter_id: str
    zone_id: str
    resource: str
    requested_quantity: int
    fulfilled_quantity: int
    external_quantity: int
    outstanding_quantity: int
    priority: str
    deadline: Optional[str] = None
    status: Literal["open", "partially_fulfilled", "fulfilled", "cancelled"]
    version: int
    updated_at: str


class VolunteerOut(Out):
    volunteer_id: str
    home_zone_id: str
    status: str
    availability: str
    vehicle_type: str
    vehicle_capacity_units: float
    active_loads: int


class ShelterOut(Out):
    shelter_id: str
    shelter_name: str
    zone_id: str
    latitude: float
    longitude: float
    capacity_beds: int
    current_occupancy: int
    free_beds: int
    operating_status: str
    version: int
    requests: Optional[list[RequestOut]] = None


class JobOut(Out):
    job_id: str
    kind: Literal["optimization", "reallocation"]
    status: Literal["queued", "running", "completed", "failed", "cancelled"]
    stage: str
    progress: Optional[int] = None
    attempts: int
    created_at: str
    result: Optional[dict[str, Any]] = None
    error: Optional[dict[str, Any]] = None


class PlanOut(Out):
    plan_id: str
    kind: Literal["optimization", "reallocation"]
    root_id: str
    version: int
    status: Literal["pending_approval", "reserving", "approved", "compensating", "failed", "rejected", "superseded", "completed"]
    strategy: str
    horizon_hours: int
    plan_start_date: str
    summary: dict[str, Any]
    hypothetical: bool = False
    data_status: str
    created_at: str


class AssignmentOut(Out):
    assignment_id: str
    centre_id: str
    destination_id: str
    destination_kind: str
    zone_id: str
    items: dict[str, int]
    load_units: float
    priority: str
    status: Literal["proposed", "available", "claimed", "pickup_confirmed", "in_transit", "delivered", "cancelled", "failed"]
    volunteer_id: Optional[str] = None
    planned_pickup: str
    planned_delivery: str
    recommended_for_you: Optional[bool] = None
    pickup_code: Optional[str] = Field(None, description="Only for the donation centre and coordinators")
    delivery_code: Optional[str] = Field(None, description="Only for the shelter and coordinators")


class NotificationOut(Out):
    notification_id: str
    type: str
    title: str
    body: str
    entities: dict[str, Any]
    read: bool
    created_at: str


class AuditOut(Out):
    audit_id: str
    at: str
    entity: str
    entity_id: str
    action: str
    actor: str
    role: str
    details: dict[str, Any]


class GeoOut(BaseModel):
    """Exactly one of `geojson` and `url` is set. `url` is a short-lived S3 link to the same GeoJSON."""
    layer: str
    geojson: Optional[dict[str, Any]] = None
    url: Optional[str] = None


