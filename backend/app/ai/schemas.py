"""Contract of the copilot. Numbers live in typed cards that are filled from tool results, never from model text."""
from __future__ import annotations

from typing import Annotated, Any, Literal, Optional

from pydantic import BaseModel, Field, StringConstraints

from ..schemas.models import Horizon, In, ScenarioIn

Zone = Annotated[str, StringConstraints(pattern=r"^Z\d{2}$")]
PlanId = Annotated[str, StringConstraints(pattern=r"^PLN-[A-Za-z0-9]{4,40}$")]
Resource = Literal["blankets", "food_packages", "warm_clothing", "shelter_beds"]
# How real a value is. The frontend shows this with every card.
Basis = Literal["observation", "inventory", "synthetic_estimate", "forecast", "scenario", "proposed_plan", "approved_plan", "completed", "operations"]


class Turn(In):
    role: Literal["user", "assistant"]
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class PageContext(In):
    """What the user is looking at. A convenience only: it grants nothing."""
    page: Annotated[str, StringConstraints(pattern=r"^[a-z-]{0,30}$")] = ""
    zone_id: Optional[Zone] = None
    plan_id: Optional[PlanId] = None
    resource: Optional[Resource] = None
    horizon: Optional[Horizon] = None
    scenario: Optional[ScenarioIn] = None


class ChatIn(In):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
    history: list[Turn] = Field([], max_length=12, description="Earlier turns of this conversation. The server keeps none.")
    context: PageContext = PageContext()


class Source(BaseModel):
    basis: Basis
    label: str
    reference: Optional[str] = Field(None, description="Plan, snapshot, scenario or model version")
    horizon_hours: Optional[int] = None
    as_of: Optional[str] = None


class Link(BaseModel):
    label: str
    to: str


class Card(BaseModel):
    type: Literal["metrics", "table", "bars", "list"]
    title: str
    source: Source
    items: list[dict[str, Any]] = Field([], description="metrics: label, value, unit, note, tone. list: title, text, tone, to.")
    columns: list[dict[str, Any]] = Field([], description="key, label, numeric. For bars, the first column is the category.")
    rows: list[dict[str, Any]] = []
    unit: Optional[str] = None
    note: Optional[str] = None


class Action(BaseModel):
    """A proposal. It does nothing until a person confirms it under /copilot/actions/{id}/confirm."""
    action_id: str
    kind: Literal["start_optimization", "start_reallocation"]
    title: str
    details: list[dict[str, str]]
    effect: str
    expires_at: str


class ToolRun(BaseModel):
    name: str
    label: str
    status: Literal["ok", "error"]
    ms: int
    error: Optional[str] = None


class ChatOut(BaseModel):
    request_id: str
    mode: Literal["ai", "rules"] = Field(description="rules = fixed templates, no language model was used for this text")
    model: Optional[str] = None
    notice: Optional[str] = None
    text: str
    cards: list[Card] = []
    actions: list[Action] = []
    links: list[Link] = []
    tools: list[ToolRun] = []
    suggestions: list[str] = []
    usage: dict[str, int] = {}
    latency_ms: int


class ToolInfo(BaseModel):
    name: str
    label: str
    description: str


class CapabilitiesOut(BaseModel):
    mode: Literal["ai", "rules"]
    provider: Optional[str] = None
    model: Optional[str] = None
    tools: list[ToolInfo]
    suggestions: list[str]
    limits: list[str]


class BriefingSection(BaseModel):
    title: str
    text: str
    cards: list[Card] = []


class BriefingOut(BaseModel):
    title: str
    generated_at: str
    generated_by: Literal["rules"] = "rules"
    hypothetical: bool = False
    sections: list[BriefingSection]
    links: list[Link] = []
    text: str
