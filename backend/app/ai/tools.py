"""The copilot's tools: thin, read-only views over the existing services.

Every tool returns cards. The user sees exactly the cards the model sees, so an answer can always be checked.
Permissions are checked here for each call with the signed-in user's context, whatever the model asked for.
No tool changes operations. The two `propose_*` tools store a draft that a person has to confirm on another endpoint.
Pickup and delivery codes are never put into a result.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Literal, Optional

from pydantic import BaseModel, Field

from ..errors import Conflict, Forbidden, NotFound
from ..schemas.models import Horizon, In, OptimizationIn, ReallocationIn, ScenarioIn
from ..services.core import COORDINATOR, OPERATOR, SHELTER, VOLUNTEER, Ctx, in_minutes, new_id, now
from ..services.intelligence import PLAN_RESOURCES
from ..repositories.store import Tx
from .schemas import Action, Card, Link, PlanId, Resource, Source, Zone

ALL = (COORDINATOR, OPERATOR, SHELTER, VOLUNTEER)
NAME = {"blankets": "blankets", "food_packages": "food packages", "warm_clothing": "warm clothing", "shelter_beds": "shelter beds"}
STRATEGY = {"balanced": "Balanced", "max_coverage": "Maximum coverage", "vulnerability_priority": "Vulnerability priority", "equity_first": "Equity first"}
BASELINE = {"fcfs": "First come, first served", "nearest_centre": "Nearest centre only", "proportional": "Proportional shares", "greedy_vulnerability": "Most vulnerable first"}
DIMENSION = {"environmental_exposure": "cold exposure", "social_susceptibility": "social vulnerability", "infrastructure_accessibility": "hard to reach", "resource_scarcity": "lack of resources"}
MOVING = ("pickup_confirmed", "in_transit")
ACTION_MINUTES = 30


@dataclass
class Result:
    summary: str                                            # complete sentences; also the answer in rule-based mode
    cards: list[Card] = field(default_factory=list)
    links: list[Link] = field(default_factory=list)
    actions: list[Action] = field(default_factory=list)

    def for_model(self) -> dict:
        d: dict[str, Any] = {"summary": self.summary, "cards": [c.model_dump(exclude_defaults=True) for c in self.cards]}
        if self.actions:
            d["proposals_waiting_for_the_user"] = [a.model_dump(include={"title", "details", "effect"}) for a in self.actions]
        return d


def num(v: float) -> str:
    """Whole number with Indian digit grouping, like the rest of the interface."""
    s = str(abs(round(v)))
    head, tail = s[:-3], s[-3:]
    return ("−" if round(v) < 0 else "") + (",".join([*_pairs(head), tail]) if head else tail)


def _pairs(h: str) -> list[str]:
    return ([h[:len(h) % 2]] if len(h) % 2 else []) + [h[i:i + 2] for i in range(len(h) % 2, len(h), 2)]


def pc(x: float, d: int = 1) -> float:
    return round(100 * x, d)


def zname(s: str) -> str:
    """"Z13 – near Chakia (demo grid)" → "near Chakia (Z13)"."""
    z, _, t = s.partition(" – ")
    t = t.replace(" (demo grid)", "")
    return f"zone {z}" if t.startswith("grid") or not t else f"{t} ({z})"


def safe(s: Any, n: int = 300) -> str:
    """Stored text written by people: one line, limited length."""
    return re.sub(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]+", " ", str(s))[:n]


def goods(i: dict) -> str:
    return ", ".join(f"{num(n)} {NAME.get(r, r)}" for r, n in i.items() if n) or "nothing"


def listed(x: list[str]) -> str:
    return x[0] if len(x) == 1 else ", ".join(x[:-1]) + " and " + x[-1] if x else "none"


# ------------------------------------------------------------------------------------------------ registry
@dataclass
class Tool:
    name: str
    label: str
    description: str
    roles: tuple
    args: type[BaseModel]
    run: Callable[[Any, Ctx, Any], Result]


TOOLS: dict[str, Tool] = {}


def tool(label: str, roles: tuple, args: type[BaseModel]):
    def add(fn):
        TOOLS[fn.__name__] = Tool(fn.__name__, label, " ".join((fn.__doc__ or "").split()), roles, args, fn)
        return fn
    return add


def allowed(ctx: Ctx) -> list[Tool]:
    return [t for t in TOOLS.values() if ctx.role in t.roles]


def schema(t: Tool) -> dict:
    """Flat JSON schema without nulls and titles, the subset both providers accept."""
    s = t.args.model_json_schema()
    props = {}
    for k, v in s.get("properties", {}).items():
        v = {**v, **next((x for x in v.get("anyOf", []) if x.get("type") != "null"), {})}
        props[k] = {a: b for a, b in v.items() if a in ("type", "enum", "const", "description", "minimum", "maximum", "pattern")}
    return {"type": "object", "properties": props, **({"required": s["required"]} if s.get("required") else {})}


def execute(app, ctx: Ctx, name: str, args: dict) -> Result:
    """The only way to run a tool. Unknown tools, other roles and invalid arguments are refused before any service is called."""
    t = TOOLS.get(name)
    if not t or ctx.role not in t.roles:
        raise Forbidden("this tool is not available for your role", code="TOOL_NOT_ALLOWED")
    return t.run(app, ctx, t.args.model_validate(args))


# ------------------------------------------------------------------------------------------------ inputs
class NoArgs(In):
    pass


class HorizonArgs(In):
    horizon: Horizon = Field(72, description="Forecast horizon in hours")


class TopArgs(In):
    limit: int = Field(5, ge=1, le=10, description="How many zones")


class ZoneArgs(In):
    zone_id: Zone = Field(description="For example Z10")


class ForecastArgs(In):
    resource: Resource = "blankets"
    zone_id: Optional[Zone] = Field(None, description="Leave out for the whole city")
    weather: Literal["demo", "live"] = Field("demo", description="live uses the real current weather forecast")


class ShortageArgs(HorizonArgs):
    resource: Optional[Resource] = Field(None, description="Leave out for all resources")


class CentreArgs(In):
    centre_id: Optional[str] = Field(None, pattern=r"^DC\d{2}$", description="For example DC01")
    resource: Optional[Literal["blankets", "food_packages", "warm_clothing"]] = None


class ShelterArgs(In):
    shelter_id: Optional[str] = Field(None, pattern=r"^SH\d{2}$", description="For example SH05")


class PlanArgs(In):
    plan_id: Optional[PlanId] = Field(None, description="Leave out for the active plan or the newest open proposal")


class AllocationArgs(PlanArgs):
    centre_id: Optional[str] = Field(None, pattern=r"^DC\d{2}$")
    destination_id: Optional[str] = Field(None, pattern=r"^(SH\d{2}|CDP-Z\d{2})$", description="Shelter (SH05) or community point (CDP-Z10)")
    zone_id: Optional[Zone] = None
    volunteer_id: Optional[str] = Field(None, pattern=r"^V\d{3}$")


class ChangeArgs(PlanArgs):
    volunteer_id: Optional[str] = Field(None, pattern=r"^V\d{3}$", description="Only changes that concern this volunteer")


class ScenarioArgs(In):
    temperature_delta_c: float = Field(0, ge=-15, le=10, description="Change in °C. A drop is negative.")
    duration_days: float = Field(3, ge=1, le=14)
    wind_delta_kmh: float = Field(0, ge=-20, le=60)
    inventory_factor: float = Field(1, ge=0, le=3, description="0.7 means 30% less stock")
    shelter_capacity_factor: float = Field(1, ge=0, le=3)
    extra_units_per_item: int = Field(0, ge=0, le=100_000, description="Hypothetical extra donations of each item")

    def scenario(self) -> ScenarioIn:
        d = self.model_dump(include={"temperature_delta_c", "duration_days", "wind_delta_kmh", "inventory_factor", "shelter_capacity_factor"})
        extra = self.extra_units_per_item
        return ScenarioIn(id="copilot", **d, additional_inventory={r: extra for r in PLAN_RESOURCES} if extra else {})

    def changes(self) -> bool:
        """True if anything but the duration differs from today. Strategy and horizon of a subclass do not count."""
        return any(getattr(self, k) != f.default for k, f in ScenarioArgs.model_fields.items() if k != "duration_days")


class ProposeArgs(ScenarioArgs):
    strategy: Literal["balanced", "max_coverage", "vulnerability_priority", "equity_first"] = "balanced"
    horizon: Horizon = 72


# ------------------------------------------------------------------------------------------------ shared readers
def forecast_source(app, h: int | None = 72, label: str = "Forecast from synthetic demand") -> Source:
    m = app.intelligence.forecasts()["meta"]
    return Source(basis="forecast", label=label, reference=m["model_version"], horizon_hours=h, as_of=m["issuance_date"])


def stock_source() -> Source:
    return Source(basis="inventory", label="Current stock ledger (synthetic demo stock)", as_of=now().isoformat(timespec="minutes"))


def ops_source(label: str = "Current operations") -> Source:
    return Source(basis="operations", label=label, as_of=now().isoformat(timespec="minutes"))


def short_rows(app, h: int, state: dict | None = None) -> dict:
    ai = app.intelligence
    return ai.shortages(state or app.state.load(), h, None, ai.frame()[0])


def plans(app, kind: str = "optimization", status: str = "", limit: int = 50) -> list[dict]:
    rows = app.store.query(f"PLAN#{kind}", status + "#" if status else "", index="g2", limit=limit, forward=False)[0]
    return sorted(rows, key=lambda p: p["created_at"], reverse=True)


def choose_plan(app, plan_id: str | None) -> dict:
    if plan_id:
        return app.plans.get(plan_id)
    roots = app.state.active_roots()
    if roots:
        return app.plans.get(roots[-1]["plan_id"])
    open_ = sorted(plans(app, status="pending_approval"), key=lambda p: bool(p.get("hypothetical")))
    if not open_:
        raise NotFound("there is no active plan and no open proposal yet", code="NO_PLAN")
    return open_[0]


def plan_source(p: dict) -> Source:
    ok = p["status"] in ("approved", "completed")
    return Source(basis="approved_plan" if ok else "proposed_plan", label=("Approved plan" if ok else f"Plan that is {p['status'].replace('_', ' ')}") + (" for a hypothetical scenario" if p.get("hypothetical") else ""),
                  reference=p["plan_id"], horizon_hours=p["horizon_hours"], as_of=p["created_at"])


def plan_link(p: dict, label: str = "Open plan") -> Link:
    return Link(label=label, to=f"/app/reallocation?id={p['plan_id']}" if p["kind"] == "reallocation" else f"/app/plans/{p['plan_id']}")


def quality(p: dict) -> str:
    """Only what the solver status proves."""
    return {"optimal": "The solver proved the allocation stage optimal within its configured gap, for this model and snapshot only. Routes are found by a heuristic.",
            "feasible_limit_reached": "The solver found a valid plan but stopped at its time limit, so a better one may exist."}.get(p.get("solver_status", ""), "It is not proven that this plan is the best one.")


def counts(loads: list[dict]) -> dict:
    n: dict = {}
    for a in loads:
        n[a["status"]] = n.get(a["status"], 0) + 1
    return n


LOAD = {"proposed": "Proposed", "available": "Waiting for a volunteer", "claimed": "Claimed", "pickup_confirmed": "Picked up", "in_transit": "In transit", "delivered": "Delivered", "cancelled": "Cancelled", "failed": "Failed"}


def load_card(loads: list[dict], title: str = "Deliveries") -> Card:
    n = counts(loads)
    return Card(type="metrics", title=title, source=ops_source(), items=[{"label": v, "value": n[k]} for k, v in LOAD.items() if n.get(k)] or [{"label": "Deliveries", "value": 0}])


# ------------------------------------------------------------------------------------------------ city
@tool("City overview", (COORDINATOR,), HorizonArgs)
def get_city_overview(app, ctx, a) -> Result:
    """Whole city: expected need, stock, uncovered need nearby, free shelter beds, deliveries and open plans. Use for general status questions."""
    st = app.state.load()
    s = short_rows(app, a.horizon, st)["summary"]
    d = f"{a.horizon // 24}d|"
    rows = [{"resource": NAME[r], "need": round(s[d + r]["demand_central"]), "supply": round(s[d + r]["supply"]), "short": round(s[d + r]["unmet"]), "critical": int(s[d + r]["zones_critical"])} for r in NAME]
    open_sh = [x for x in st["shelters"] if x["operating_status"] == "open"]
    beds = sum(x["capacity_beds"] - x["current_occupancy"] for x in open_sh)
    loads = app.state.current()
    pend = plans(app, status="pending_approval") + plans(app, "reallocation", "pending_approval")
    worst = max(rows, key=lambda r: r["short"])
    text = (f"Over the next {a.horizon} hours, {num(worst['short'])} {worst['resource']} are expected to be missing near the people who need them. That is the largest gap. "
            f"{num(beds)} beds are free in {len(open_sh)} open shelters. {len(pend)} proposal{'s' if len(pend) != 1 else ''} wait{'s' if len(pend) == 1 else ''} for a decision.")
    return Result(text, [Card(type="table", title="Need and stock", source=forecast_source(app, a.horizon), columns=[{"key": "resource", "label": "Item"}, {"key": "need", "label": "Expected need", "numeric": True}, {"key": "supply", "label": "In stock", "numeric": True},
                                                                                                                {"key": "short", "label": "Short nearby", "numeric": True}, {"key": "critical", "label": "Critical zones", "numeric": True}], rows=rows,
                              note="Short nearby = need that centres within 5 km cannot cover, before any new plan."),
                         Card(type="metrics", title="Operations", source=ops_source(), items=[{"label": "Free beds", "value": beds}, {"label": "Open shelters", "value": len(open_sh)},
                                                                                            {"label": "Deliveries under way", "value": sum(x["status"] in ("claimed", *MOVING) for x in loads)}, {"label": "Open proposals", "value": len(pend)}])],
                  [Link(label="Open command centre", to="/app/overview")])


@tool("Priority zones", (COORDINATOR,), TopArgs)
def get_priority_zones(app, ctx, a) -> Result:
    """Zones with the highest vulnerability score and their shortages. Use for 'which areas need help first'."""
    z = sorted(app.intelligence.vulnerability()["zones"], key=lambda x: -x["vulnerability_score"])[:a.limit]
    by: dict = {}
    for s in short_rows(app, 72)["shortages"]:
        if s["shortage_category"].startswith("critical"):
            by.setdefault(s["zone_id"], []).append(NAME[s["resource"]])
    rows = [{"zone_id": x["zone_id"], "zone": zname(x["zone_name"]), "score": round(x["vulnerability_score"], 1), "risk": x["risk_category"], "critical": ", ".join(by.get(x["zone_id"], [])) or "none"} for x in z]
    both = [r["zone"] for r in rows if r["critical"] != "none"]
    text = (f"The highest planning priority is {rows[0]['zone']} with a score of {rows[0]['score']} out of 100 ({rows[0]['risk']}). "
            + (f"Among the top {len(rows)}, {listed(both)} also {'has' if len(both) == 1 else 'have'} a critical shortage expected within 72 hours." if both else f"None of the top {len(rows)} has a critical shortage expected within 72 hours."))
    return Result(text, [Card(type="table", title="Highest-priority zones", source=Source(basis="synthetic_estimate", label="Vulnerability index, partly synthetic inputs", reference=app.intelligence.vulnerability()["meta"]["model_version"]),
                              columns=[{"key": "zone", "label": "Zone"}, {"key": "score", "label": "Score", "numeric": True}, {"key": "risk", "label": "Level"}, {"key": "critical", "label": "Critical within 72 h"}], rows=rows,
                              note="A relative planning priority from 0 to 100 for demonstration zones, not official wards.")],
                  [Link(label=f"Show {rows[0]['zone_id']} on the map", to=f"/app/digital-twin?zone={rows[0]['zone_id']}")])


@tool("Zone explanation", ALL, ZoneArgs)
def explain_zone(app, ctx, a) -> Result:
    """Why one zone has its vulnerability score: contribution of each dimension, main risk factors and data quality."""
    v = app.intelligence.vulnerability_zone(a.zone_id)
    f = v["top_risk_factor_details"]
    dim = sorted(v["dimension_contributions"].items(), key=lambda x: -x[1])
    words = {k: DIMENSION.get(k, k.replace("_", " ")) for k, _ in dim}
    synth = pc(1 - v["data_provenance_share"].get("real", 0) - v["data_provenance_share"].get("real_derived", 0), 0)
    text = (f"{zname(v['zone_name'])[0].upper() + zname(v['zone_name'])[1:]} scores {round(v['vulnerability_score'], 1)} out of 100 ({v['risk_category']}), rank {v['priority_rank']} of {v['n_zones']}. "
            f"{words[dim[0][0]].capitalize()} adds most, {round(dim[0][1], 1)} points. The main factors are {listed([x['label'].lower() for x in f[:3]])}. "
            f"About {synth:.0f}% of the score rests on synthetic or estimated data.")
    return Result(text, [Card(type="bars", title="What makes up the score", unit="points", source=Source(basis="synthetic_estimate", label="Vulnerability index", reference=v["model_version"]), columns=[{"key": "part", "label": "Part"}, {"key": "points", "label": "Points", "numeric": True}],
                              rows=[{"part": words[k].capitalize(), "points": round(x, 1)} for k, x in dim]),
                         Card(type="table", title="Main factors", source=Source(basis="synthetic_estimate", label="Vulnerability index", reference=v["model_version"]), columns=[{"key": "factor", "label": "Factor"}, {"key": "points", "label": "Points", "numeric": True}, {"key": "data", "label": "Data"}],
                              rows=[{"factor": x["label"], "points": round(x["contribution"], 1), "data": x["provenance"].replace("_", " ")} for x in f], note="Factors describe how the index is built. They do not prove causes.")],
                  [Link(label="Show on the map", to=f"/app/digital-twin?zone={a.zone_id}")] if ctx.role == COORDINATOR else [])


@tool("Demand forecast", ALL, ForecastArgs)
def get_forecast(app, ctx, a) -> Result:
    """Daily demand forecast (24, 48 and 72 hours ahead) for one resource, city-wide or for one zone with range and reasons."""
    ai = app.intelligence
    f = ai.forecasts(None, a.weather == "live")
    rows = [x for x in f["forecasts"] if x["resource"] == a.resource and a.zone_id in (None, x["zone_id"])]
    if not rows:
        raise NotFound(f"no forecast for {a.zone_id}")
    live = a.weather == "live"
    src = Source(basis="forecast", label="Forecast with live weather, synthetic demand" if live else "Forecast from synthetic demand and simulated weather", reference=f["meta"]["model_version"], as_of=f["meta"].get("issuance_date") or rows[0]["issuance_date"])
    name, day = NAME[a.resource], {}
    for x in rows:
        k = day.setdefault(int(x["horizon_hours"]), {"hours": f"{int(x['horizon_hours'])} h", "date": x["target_date"], "need": 0.0, "low": x["lower"], "high": x["upper"]})
        k["need"] += x["point"]
    t = [{k: (round(v) if isinstance(v, float) else v) for k, v in day[h].items()} for h in sorted(day)]
    top = max(t, key=lambda x: x["need"])
    cols = [{"key": "hours", "label": "Ahead"}, {"key": "date", "label": "Date"}, {"key": "need", "label": "Expected", "numeric": True}]
    links = [Link(label="Open forecast", to=f"/app/forecasts?zone={a.zone_id or ''}&resource={a.resource}")] if ctx.role == COORDINATOR else []
    per = "occupied beds on that day" if a.resource == "shelter_beds" else "new need on that day"
    if not a.zone_id:
        z = sorted((x for x in rows if x["horizon_hours"] == 72), key=lambda x: -x["point"])[:3]
        text = f"City-wide need for {name} peaks at {num(top['need'])} on {top['date']}. At 72 hours, the most is expected in {listed([zname(x['zone_name']) for x in z])}."
        return Result(text, [Card(type="table", title=f"Forecast for {name}, whole city", source=src, columns=cols, rows=[{k: r[k] for k in ("hours", "date", "need")} for r in t], note=f"Each row is the {per}. Rows are separate days. A range exists for zones only."),
                             Card(type="table", title="Highest need at 72 hours", source=src, columns=[{"key": "zone", "label": "Zone"}, {"key": "need", "label": "Expected", "numeric": True}, {"key": "low", "label": "Low", "numeric": True}, {"key": "high", "label": "High", "numeric": True}],
                                  rows=[{"zone": zname(x["zone_name"]), "need": round(x["point"]), "low": round(x["lower"]), "high": round(x["upper"])} for x in z])], links)
    zn = zname(rows[0]["zone_name"])
    text = f"{zn[0].upper() + zn[1:]}: the need for {name} peaks at {num(top['need'])} on {top['date']}, with a likely range of {num(top['low'])} to {num(top['high'])}."
    cards = [Card(type="table", title=f"Forecast for {name}, {zn}", source=src, columns=[*cols, {"key": "low", "label": "Low", "numeric": True}, {"key": "high", "label": "High", "numeric": True}], rows=t, note=f"Each row is the {per}. Low to high is the calibrated P10 to P90 range.")]
    if not live:
        e = ai.explain_forecast(a.zone_id, 72, a.resource, None)
        g = sorted(e["group_contributions"].items(), key=lambda x: -abs(x[1]))
        label = {"history": "Recent demand", "weather": "Weather", "demographics": "Who lives there", "vulnerability": "Vulnerability"}
        text += f" {label.get(g[0][0], g[0][0])} influences the model most. This is an association in the model, not a proven cause."
        cards.append(Card(type="bars", title="Influence on the 72-hour forecast", unit="log scale", source=src, columns=[{"key": "part", "label": "Group"}, {"key": "points", "label": "Influence", "numeric": True}],
                          rows=[{"part": label.get(k, k), "points": round(v, 2)} for k, v in g], note="Positive values raise the forecast, negative values lower it."))
    return Result(text, cards, links)


@tool("Shortages", (COORDINATOR,), ShortageArgs)
def get_shortages(app, ctx, a) -> Result:
    """Which resources run short, where, and how many extra units near those zones would close the gap. Uses current stock."""
    s = short_rows(app, a.horizon)
    d = f"{a.horizon // 24}d|"
    tot = sorted(({"resource": NAME[r], "key": r, "need": round(x["demand_central"]), "supply": round(x["supply"]), "short": round(x["unmet"]), "careful": round(x["unmet_conservative"]), "critical": int(x["zones_critical"])}
                  for r in NAME if a.resource in (None, r) for x in [s["summary"][d + r]]), key=lambda x: -x["short"] / max(1, x["need"]))
    names = app.intelligence.fe.zone_names
    worst = sorted((x for x in s["shortages"] if a.resource in (None, x["resource"]) and x["unmet_demand"] >= 0.5), key=lambda x: -x["unmet_demand"])[:6]
    top = tot[0]
    if not top["short"]:
        text = f"With the central forecast, no shortage of {top['resource'] if a.resource else 'any item'} is expected nearby within {a.horizon} hours."
    else:
        text = (f"With today's forecast and stock, {top['resource']} {'are' if top['resource'] != 'warm clothing' else 'is'} under the most pressure relative to need: {num(top['short'])} of {num(top['need'])} cannot be covered within 5 km over {a.horizon} hours. "
                f"About {num(top['short'])} more, placed near the affected zones, would close this gap in the central forecast. In the cautious forecast the gap is {num(top['careful'])}.")
        if top["supply"] >= top["need"]:
            text += " The city holds enough in total, so the problem is where the stock is. A plan can move it." if top["key"] != "shelter_beds" else " The city has enough beds in total, but not in the zones that need them."
    src = forecast_source(app, a.horizon, "Forecast against current stock")
    return Result(text, [Card(type="table", title=f"Shortages within {a.horizon} hours", source=src, columns=[{"key": "resource", "label": "Item"}, {"key": "need", "label": "Need", "numeric": True}, {"key": "supply", "label": "In stock", "numeric": True}, {"key": "short", "label": "Short nearby", "numeric": True},
                                                                                                       {"key": "careful", "label": "Cautious", "numeric": True}, {"key": "critical", "label": "Critical zones", "numeric": True}], rows=[{k: v for k, v in r.items() if k != "key"} for r in tot],
                              note="Cautious uses the upper end of each zone's range. Stock already reserved for a plan is not counted. For beds, need is the fullest night and stock is all beds."),
                         Card(type="table", title="Largest gaps", source=src, columns=[{"key": "zone", "label": "Zone"}, {"key": "resource", "label": "Item"}, {"key": "short", "label": "Short", "numeric": True}, {"key": "covered", "label": "Covered, %", "numeric": True}],
                              rows=[{"zone": zname(names[x["zone_id"]]), "resource": NAME[x["resource"]], "short": round(x["unmet_demand"]), "covered": round(x["coverage_pct"])} for x in worst])],
                  [Link(label="Show shortages on the map", to="/app/digital-twin?layer=shortage")])


# ------------------------------------------------------------------------------------------------ sites and people
@tool("Donation centre stock", (COORDINATOR, OPERATOR), CentreArgs)
def get_donation_inventory(app, ctx, a) -> Result:
    """Available, reserved and in-transit stock of donation centres. For one centre also its pickups and reservations. Operators see their own centre."""
    cid = a.centre_id or (ctx.centre_id if ctx.role == OPERATOR else None)
    if cid:
        ctx.centre(cid)
        app.state.one("CENTRE", cid)
    res = [a.resource] if a.resource else list(PLAN_RESOURCES)
    centres = [cid] if cid else [c["centre_id"] for c in app.state.all("CENTRE")]
    inv = app.state.inventory(centres)
    if cid:
        rows = [{"resource": NAME[r], **{k: inv[cid][r][k] for k in ("available", "reserved", "in_transit", "incoming")}} for r in res]
        loads = [x for x in app.state.current() if x["centre_id"] == cid]
        held, _ = app.store.query(f"CENTRE#{cid}#RES", "active#", index="g1", limit=100)
        due = sorted((x for x in loads if x["status"] == "claimed"), key=lambda x: x.get("planned_pickup", ""))[:8]
        text = f"{cid} has {goods({r: inv[cid][r]['available'] for r in res})} available. {len(due)} claimed load{'s' if len(due) != 1 else ''} wait{'s' if len(due) == 1 else ''} for pickup, and {len(held)} reservation{'s' if len(held) != 1 else ''} hold{'s' if len(held) == 1 else ''} stock."
        cards = [Card(type="table", title=f"Stock at {cid}", source=stock_source(), columns=[{"key": "resource", "label": "Item"}, *({"key": k, "label": k.replace("_", " ").capitalize(), "numeric": True} for k in ("available", "reserved", "in_transit", "incoming"))], rows=rows,
                      note="Reserved stock belongs to an approved plan or a claimed load and is released if that is cancelled or expires."), load_card(loads, "Loads leaving this centre")]
        if due:
            cards.append(Card(type="table", title="Next pickups", source=ops_source(), columns=[{"key": "load", "label": "Load"}, {"key": "to", "label": "To"}, {"key": "items", "label": "Items"}, {"key": "volunteer", "label": "Volunteer"}],
                              rows=[{"load": x["shipment_id"], "to": x["destination_id"], "items": goods(x["items"]), "volunteer": x.get("volunteer_id") or "none"} for x in due]))
        return Result(text, cards, [Link(label="Open centre", to=f"/app/donations?centre={cid}" if ctx.role == COORDINATOR else "/app/donations")])
    key = res[0] if a.resource else "blankets"
    rows = sorted(({"centre": c, **{r: inv[c][r]["available"] for r in res}} for c in centres), key=lambda x: -x[key])
    some = [r for r in rows if r[key] > 0]
    most = listed([f"{r['centre']} ({num(r[key])})" for r in some[:3]])
    text = (f"{len(some)} of {len(rows)} centres have {NAME[key]} available, {num(sum(r[key] for r in rows))} in total. Most are at {most}." if some else f"No centre has {NAME[key]} available.")
    return Result(text, [Card(type="table", title="Available stock by centre", source=stock_source(), columns=[{"key": "centre", "label": "Centre"}, *({"key": r, "label": NAME[r].capitalize(), "numeric": True} for r in res)], rows=rows)], [Link(label="Open donation centres", to="/app/donations")])


@tool("Shelter status", (COORDINATOR, SHELTER), ShelterArgs)
def get_shelter_status(app, ctx, a) -> Result:
    """Free beds, open requests and incoming deliveries of shelters. Shelter managers see their own shelter."""
    sid = a.shelter_id or (ctx.shelter_id if ctx.role == SHELTER else None)
    if sid:
        ctx.shelter(sid)
        d = app.shelters.detail(sid)
        free = d["capacity_beds"] - d["current_occupancy"]
        req = [{"resource": NAME[q["resource"]], "needed": q["requested_quantity"], "open": q["outstanding_quantity"], "priority": q["priority"], "status": q["status"].replace("_", " ")} for q in d["requests"] if q["status"] != "cancelled"]
        inc = [x for x in app.state.current() if x["destination_id"] == sid and x["status"] in ("available", "claimed", *MOVING)]
        left = {q["resource"]: 0 for q in d["requests"]}
        for q in d["requests"]:
            if q["status"] != "cancelled":
                left[q["resource"]] += q["outstanding_quantity"]
        text = f"{sid} has {num(free)} free beds of {num(d['capacity_beds'])} and is {d['operating_status']}. Still needed: {goods(left)}. {len(inc)} deliver{'ies are' if len(inc) != 1 else 'y is'} planned or on the way."
        cards = [Card(type="metrics", title=f"Shelter {sid}", source=ops_source("Shelter record"), items=[{"label": "Free beds", "value": free}, {"label": "Beds", "value": d["capacity_beds"]}, {"label": "People staying", "value": d["current_occupancy"]}]),
                 Card(type="table", title="Requests", source=ops_source("Shelter requests"), columns=[{"key": "resource", "label": "Item"}, {"key": "needed", "label": "Needed", "numeric": True}, {"key": "open", "label": "Open", "numeric": True}, {"key": "priority", "label": "Priority"}, {"key": "status", "label": "Status"}], rows=req)]
        if inc:
            cards.append(Card(type="table", title="Incoming deliveries", source=ops_source(), columns=[{"key": "load", "label": "Load"}, {"key": "from", "label": "From"}, {"key": "items", "label": "Items"}, {"key": "status", "label": "Status"}],
                              rows=[{"load": x["shipment_id"], "from": x["centre_id"], "items": goods(x["items"]), "status": LOAD[x["status"]]} for x in inc[:10]]))
        return Result(text, cards, [Link(label="Open shelter", to=f"/app/shelters?shelter={sid}" if ctx.role == COORDINATOR else "/app/shelters")])
    st = app.state.load()
    rows = sorted(({"shelter": s["shelter_id"], "zone": s["zone_id"], "free": s["capacity_beds"] - s["current_occupancy"], "used": pc(s["current_occupancy"] / max(1, s["capacity_beds"]), 0), "status": s["operating_status"],
                    "blankets": st["outstanding"].get((s["shelter_id"], "blankets"), 0)} for s in st["shelters"]), key=lambda x: x["free"])
    op = [r for r in rows if r["status"] == "open"]
    few = listed([f"{r['shelter']} ({num(r['free'])})" for r in op[:3]])
    text = f"{num(sum(r['free'] for r in op))} beds are free in {len(op)} open shelters. The fewest are at {few}." if op else "No shelter is open."
    return Result(text, [Card(type="table", title="Shelters with the fewest free beds", source=ops_source("Shelter records"), columns=[{"key": "shelter", "label": "Shelter"}, {"key": "zone", "label": "Zone"}, {"key": "free", "label": "Free beds", "numeric": True}, {"key": "used", "label": "Used, %", "numeric": True},
                                                                                                                             {"key": "blankets", "label": "Blankets needed", "numeric": True}], rows=[{k: v for k, v in r.items() if k != "status"} for r in op[:8]])], [Link(label="Open shelters", to="/app/shelters")])


@tool("My deliveries", (VOLUNTEER,), NoArgs)
def get_my_deliveries(app, ctx, a) -> Result:
    """The volunteer's own current loads, their status, next step and the reasons from the plan."""
    items, _ = app.store.query(f"VOLUNTEER#{ctx.volunteer_id}#ASSIGN", index="g1", limit=50)
    cur = [x for x in items if x["status"] in ("claimed", *MOVING)]
    done = sum(x["status"] == "delivered" for x in items)
    if not cur:
        return Result(f"You have no current load. You delivered {done} load{'s' if done != 1 else ''} so far. Open “Available” to see loads you can carry.", [load_card(items, "My loads")], [Link(label="Open my deliveries", to="/app/assignments")])
    step = {"claimed": "go to the centre and confirm pickup with its code", "pickup_confirmed": "mark that you are leaving", "in_transit": "deliver and enter the code from the shelter"}
    x = sorted(cur, key=lambda i: (i["status"] == "claimed", i.get("planned_pickup", "")))[0]
    why = []
    if not x["root_id"].startswith("DIRECT"):
        p = app.plans.get(x["plan_id"])
        e = next((d["explanation"] for d in app.blobs.get(p["blob_prefix"] + "details.json") if d["shipment_id"] == x["shipment_id"]), None) if _has(app, p) else None
        why = [{"title": "Why this centre", "text": e["centre_reason"]}, {"title": "Why you", "text": e["volunteer_reason"]}] if e and x.get("planned_volunteer_id") == ctx.volunteer_id else []
    text = f"You have {len(cur)} current load{'s' if len(cur) != 1 else ''}. Next, load {x['shipment_id']} from {x['centre_id']} to {x['destination_id']}: {step[x['status']]}."
    cards = [Card(type="table", title="My current loads", source=ops_source(), columns=[{"key": "load", "label": "Load"}, {"key": "from", "label": "From"}, {"key": "to", "label": "To"}, {"key": "items", "label": "Items"}, {"key": "status", "label": "Status"}],
                  rows=[{"load": i["shipment_id"], "from": i["centre_id"], "to": i["destination_id"], "items": goods(i["items"]), "status": LOAD[i["status"]]} for i in cur])]
    if why:
        cards.append(Card(type="list", title=f"Reasons for {x['shipment_id']}", source=plan_source(p), items=why, note="Planned roads and times, not live traffic."))
    return Result(text, cards, [Link(label="Open my deliveries", to="/app/assignments")])


def _has(app, p: dict) -> bool:
    try:
        return bool(app.blobs.get(p["blob_prefix"] + "details.json"))
    except Exception:                                        # plans older than the storage period
        return False


# ------------------------------------------------------------------------------------------------ plans
@tool("Plan review", (COORDINATOR,), PlanArgs)
def get_plan(app, ctx, a) -> Result:
    """One relief plan: status, coverage, worst zone, solver status, unmet need with reasons, warnings and what to check before approval."""
    p = choose_plan(app, a.plan_id)
    s, k = p["summary"], p["blob_prefix"]
    unmet = app.blobs.get(k + "unmet.json") if p["kind"] == "optimization" and _has(app, p) else []
    stale = app.plans.staleness(p) if p["status"] == "pending_approval" else []
    text = (f"This {STRATEGY.get(p['strategy'], p['strategy']).lower()} plan meets {pc(s['coverage'])}% of the planned need over {p['horizon_hours']} hours, and {pc(s['min_zone_coverage'])}% in the worst-served zone. Its status is {p['status'].replace('_', ' ')}. "
            + (f"{num(s['total_unmet'])} items stay uncovered. " if s["total_unmet"] else "Nothing stays uncovered. ") + quality(p))
    if unmet:
        text += f" The largest gap is {num(unmet[0]['unmet'])} {NAME.get(unmet[0]['resource'], unmet[0]['resource'])} in {unmet[0].get('zone_id') or unmet[0].get('destination_id')}. Reason given by the optimiser: {safe(unmet[0].get('reason') or unmet[0].get('explanation'))}."
    check = []
    if p["status"] == "pending_approval":
        check = [{"title": "Plan is out of date", "text": safe(x), "tone": "bad"} for x in stale]
        if p.get("hypothetical"):
            check.append({"title": "Hypothetical scenario", "text": "This plan was made for a simulated situation. Approving it would reserve real stock.", "tone": "warn"})
        if s["total_unmet"]:
            check.append({"title": "Uncovered need", "text": f"{num(s['total_unmet'])} items are missing. Decide whether more stock can be found first.", "tone": "warn"})
        if s["critical_zone_resource_pairs"]:
            check.append({"title": "Critical gaps", "text": f"{num(s['critical_zone_resource_pairs'])} zone and item pairs stay critical.", "tone": "bad"})
        check.append({"title": "Volunteers", "text": f"The plan needs {num(s['volunteers_used'])} volunteers for {round(s['duty_hours'], 1)} hours in total. They still have to claim the loads.", "tone": "info"})
    cards = [Card(type="metrics", title="Plan", source=plan_source(p), items=[{"label": "Need met", "value": pc(s["coverage"]), "unit": "%"}, {"label": "Worst-served zone", "value": pc(s["min_zone_coverage"]), "unit": "%"}, {"label": "Items uncovered", "value": round(s["total_unmet"])},
                                                                           {"label": "Distance", "value": round(s["road_km"]), "unit": "km"}, {"label": "Volunteers", "value": s["volunteers_used"]}])]
    if check:
        cards.append(Card(type="list", title="Check before approval", source=plan_source(p), items=check))
    if unmet:
        cards.append(Card(type="table", title="Largest uncovered need", source=plan_source(p), columns=[{"key": "zone", "label": "Zone"}, {"key": "resource", "label": "Item"}, {"key": "missing", "label": "Missing", "numeric": True}, {"key": "reason", "label": "Reason"}],
                          rows=[{"zone": u.get("zone_id") or u.get("destination_id"), "resource": NAME.get(u["resource"], u["resource"]), "missing": round(u["unmet"]), "reason": safe(u.get("reason") or u.get("explanation"))} for u in unmet[:5]]))
    return Result(text, cards, [plan_link(p, "Review plan"), Link(label="Show on the map", to=f"/app/digital-twin?plan={p['plan_id']}")])


@tool("Allocation reasons", (COORDINATOR,), AllocationArgs)
def explain_allocation(app, ctx, a) -> Result:
    """Why a plan sends given quantities from a centre to a shelter or zone with certain volunteers. Filter by centre, destination, zone or volunteer."""
    p = choose_plan(app, a.plan_id)
    f = {k: v for k, v in a.model_dump(exclude={"plan_id"}).items() if v}
    rows = [d for d in app.blobs.get(p["blob_prefix"] + "details.json") if all(d.get(k) == v for k, v in f.items())]
    if not rows:
        raise NotFound(f"this plan has no load for {', '.join(f.values()) or 'these filters'}", {"plan_id": p["plan_id"]})
    rank = {"critical": 0, "high": 1}
    rows.sort(key=lambda d: (rank.get(d["priority"], 2), -d["load_units"]))
    tot: dict = {}
    for d in rows:
        for r, n in d["items"].items():
            tot[r] = tot.get(r, 0) + n
    x, e = rows[0], rows[0]["explanation"]
    s = p["summary"]
    text = (f"The plan has {len(rows)} load{'s' if len(rows) != 1 else ''}{' for ' + listed(list(f.values())) if f else ''}, {goods(tot)} in total. For example, {x['shipment_id']}: {safe(e['centre_reason'])} {safe(e['destination_reason'], 400)}")
    if not f:
        text += f" Fairness: the worst-served zone reaches {pc(s['min_zone_coverage'])}% while the city reaches {pc(s['coverage'])}%."
    cards = [Card(type="list", title=f"Reasons for {x['shipment_id']}", source=plan_source(p), items=[{"title": "Destination and quantity", "text": safe(e["destination_reason"], 400)}, {"title": "Centre", "text": safe(e["centre_reason"])}, {"title": "Volunteer", "text": safe(e["volunteer_reason"])}], note=quality(p)),
             Card(type="table", title="Loads", source=plan_source(p), columns=[{"key": "load", "label": "Load"}, {"key": "from", "label": "From"}, {"key": "to", "label": "To"}, {"key": "items", "label": "Items"}, {"key": "volunteer", "label": "Volunteer"}, {"key": "km", "label": "Km", "numeric": True}],
                  rows=[{"load": d["shipment_id"], "from": d["centre_id"], "to": d["destination_id"], "items": goods(d["items"]), "volunteer": d["volunteer_id"], "km": round(d["direct_road_km"], 1)} for d in rows[:6]], note="Planned road distances, not live traffic." + (f" Showing 6 of {len(rows)}." if len(rows) > 6 else "")),
             Card(type="metrics", title="Fairness in this plan", source=plan_source(p), items=[{"label": "Need met in the city", "value": pc(s["coverage"]), "unit": "%"}, {"label": "Worst-served zone", "value": pc(s["min_zone_coverage"]), "unit": "%"}])]
    return Result(text, cards, [plan_link(p)])


METRICS = (("coverage", "Need met, %", max, True), ("min_zone_coverage", "Worst zone, %", max, True), ("critical_zone_resource_pairs", "Critical gaps", min, False), ("road_km", "Distance, km", min, False), ("volunteers_used", "Volunteers", min, False))


@tool("Strategy comparison", (COORDINATOR,), PlanArgs)
def compare_allocation_strategies(app, ctx, a) -> Result:
    """Compares a plan with first come first served, nearest centre, proportional shares and most-vulnerable-first on the same stock and need. Use for fairness questions."""
    p = choose_plan(app, a.plan_id)
    c = app.blobs.get(p["blob_prefix"] + "comparison.json") if p["kind"] == "optimization" else {}
    if not c.get("baselines"):
        raise NotFound("this plan was calculated without a comparison", {"plan_id": p["plan_id"]}, code="NO_COMPARISON")
    me = STRATEGY.get(p["strategy"], p["strategy"])
    all_ = {me: c["selected"], **{BASELINE[k]: v for k, v in c["baselines"].items()}}
    rows = [{"method": n, **{k: pc(s[k]) if share else round(s[k]) for k, _, _, share in METRICS}} for n, s in all_.items()]
    best = {k: f(r[k] for r in rows) for k, _, f, _ in METRICS}
    fair = [r["method"] for r in rows if r["min_zone_coverage"] == best["min_zone_coverage"]]
    mine, prop = rows[0], next((r for r in rows if r["method"] == BASELINE["proportional"]), None)
    if len(fair) == len(rows):
        text = f"All methods reach the same {best['min_zone_coverage']}% in the worst-served zone, so none is fairer by this measure here. "
    else:
        text = f"For the worst-served zone, {listed(fair)} {'is' if len(fair) == 1 else 'are'} best here with {best['min_zone_coverage']}%. "
    if prop:
        d = prop["min_zone_coverage"] - mine["min_zone_coverage"]
        text += f"The {me.lower()} plan reaches {mine['min_zone_coverage']}% there and drives {num(mine['road_km'])} km, against {prop['min_zone_coverage']}% and {num(prop['road_km'])} km for proportional shares. "
        if abs(d) < 0.5:
            text += "That difference in fairness is too small to matter. " if d else ""
        elif d > 0:
            text += "So proportional shares are slightly fairer to that zone, because they split every item evenly, while the plan also weighs vulnerability and distance. "
    fc = next((r for r in rows if r["method"] == BASELINE["fcfs"]), None)
    if fc:
        text += f"First come, first served leaves its worst zone at {fc['min_zone_coverage']}% with {num(fc['critical_zone_resource_pairs'])} critical gaps."
    return Result(text.strip(), [Card(type="bars", title="Need met: city and worst zone", unit="%", source=plan_source(p), columns=[{"key": "method", "label": "Method"}, {"key": "coverage", "label": "City", "numeric": True}, {"key": "min_zone_coverage", "label": "Worst zone", "numeric": True}],
                                      rows=[{k: r[k] for k in ("method", "coverage", "min_zone_coverage")} for r in rows]),
                                 Card(type="table", title="All measures", source=plan_source(p), columns=[{"key": "method", "label": "Method"}, *({"key": k, "label": n, "numeric": True} for k, n, _, _ in METRICS)], rows=rows,
                                      note="Same stock and need for every method. Other optimiser strategies need their own calculation.")], [plan_link(p, "Open comparison")])


@tool("Plan changes", (COORDINATOR,), ChangeArgs)
def get_plan_changes(app, ctx, a) -> Result:
    """Proposed and approved revisions of plans: what triggered them, what changes, and why a volunteer's delivery changed."""
    rows = [p for p in plans(app, "reallocation", limit=30) if p["status"] in ("pending_approval", "approved", "superseded", "rejected")]
    link = [Link(label="Review plan changes", to="/app/reallocation")]
    if a.plan_id:
        p = app.plans.get(a.plan_id)
        if p["kind"] != "reallocation":
            raise NotFound("this is not a plan change", {"plan_id": a.plan_id})
        rows = [p]
    if a.volunteer_id:
        app.state.one("VOLUNTEER", a.volunteer_id)
        found = []
        for p in rows[:8]:
            c = app.blobs.get(p["blob_prefix"] + "comparison.json")
            for x in c["modified"]:
                if a.volunteer_id in (x["volunteer_id"], x["was"]["volunteer_id"]):
                    found.append((p, x["shipment_id"], f"moved from {x['was']['volunteer_id']} to {x['volunteer_id']}" if x["volunteer_id"] != x["was"]["volunteer_id"] else "has a new time"))
            found += [(p, x["shipment_id"], "cancelled") for x in c["cancelled"] if x.get("volunteer_id") == a.volunteer_id]
            found += [(p, x["shipment_id"], "new") for x in c["new"] if x["volunteer_id"] == a.volunteer_id]
        if not found:
            return Result(f"No recorded plan change concerns {a.volunteer_id}.", [], link)
        p, ship, what = found[0]
        return Result(f"{ship} {'is' if what in ('new', 'cancelled') else ''} {what} in revision {p['plan_id']} ({p['status'].replace('_', ' ')}). The trigger was: {safe(p.get('reason'))}".replace("  ", " "),
                      [Card(type="table", title=f"Changes for {a.volunteer_id}", source=plan_source(p), columns=[{"key": "load", "label": "Load"}, {"key": "change", "label": "Change"}, {"key": "status", "label": "Revision"}, {"key": "why", "label": "Trigger"}],
                            rows=[{"load": s, "change": w, "status": q["status"].replace("_", " "), "why": safe(q.get("reason"))} for q, s, w in found[:8]])], link)
    pend = rows if a.plan_id else [p for p in rows if p["status"] == "pending_approval"]
    if not pend:
        last = f" The latest revision was {rows[0]['status'].replace('_', ' ')}." if rows else ""
        return Result("No plan change waits for a decision." + last, [], link)
    cards, p = [], pend[0]
    for q in pend[:3]:
        n = q["counts"]
        cards.append(Card(type="metrics", title=safe(q.get("reason"), 120), source=plan_source(q), items=[{"label": k, "value": n[v]} for k, v in (("New loads", "new"), ("Changed", "modified"), ("Cancelled", "cancelled"), ("Unchanged", "unchanged"), ("On the road, protected", "in_transit_preserved"))]))
    n = p["counts"]
    stale = app.plans.staleness(p)
    intro = f"This plan change is {p['status'].replace('_', ' ')}. It was" if a.plan_id else f"{len(pend)} plan change{'s wait' if len(pend) != 1 else ' waits'} for a decision. The newest was"
    return Result(f"{intro} triggered by this: {safe(p.get('reason'))} It adds {n['new']}, changes {n['modified']} and cancels {n['cancelled']} loads. {n['in_transit_preserved']} loads on the road stay untouched."
                  + (f" It is out of date: {safe(stale[0])}" if stale else ""), cards, link)


# ------------------------------------------------------------------------------------------------ scenarios
def scenario_words(a: ScenarioArgs) -> str:
    w = []
    if a.temperature_delta_c:
        w.append(f"{abs(a.temperature_delta_c):g} °C {'colder' if a.temperature_delta_c < 0 else 'warmer'}")
    if a.wind_delta_kmh:
        w.append(f"wind {a.wind_delta_kmh:+g} km/h")
    if a.inventory_factor != 1:
        w.append(f"stock at {a.inventory_factor * 100:g}%")
    if a.shelter_capacity_factor != 1:
        w.append(f"beds at {a.shelter_capacity_factor * 100:g}%")
    if a.extra_units_per_item:
        w.append(f"{num(a.extra_units_per_item)} extra of each item")
    return ", ".join(w) + f" for {a.duration_days:g} day{'s' if a.duration_days != 1 else ''}"


@tool("Scenario simulation", (COORDINATOR,), ScenarioArgs)
def simulate_scenario(app, ctx, a) -> Result:
    """Hypothetical what-if with the real scenario engine: colder or warmer weather, wind, stock, beds or extra donations. Changes nothing. Volunteer numbers cannot be simulated."""
    if not a.changes():
        raise NotFound("name at least one change, for example a temperature drop in °C", code="EMPTY_SCENARIO")
    st = app.state.load()
    r = app.intelligence.simulate(a.scenario().engine(), None, st)
    f, v = r["forecast"], r["vulnerability"]["summary"]
    base = short_rows(app, 72, st)["summary"]
    new: dict = {}
    for x in f["shortages_scenario"]:
        new[x["resource"]] = new.get(x["resource"], 0) + x["unmet_demand"]
    d = f["summary"]["city_demand"]
    rows = [{"resource": NAME[k], "before": round(d[f"{k}|72h"]["baseline"]), "after": round(d[f"{k}|72h"]["scenario"]), "change": round(d[f"{k}|72h"]["change_pct"]), "short_before": round(base[f"3d|{k}"]["unmet"]), "short_after": round(new.get(k, 0))} for k in NAME]
    worst = max(rows, key=lambda x: x["short_after"])
    names = app.intelligence.fe.zone_names
    top = sorted(f["shortages_scenario"], key=lambda x: -x["unmet_demand"])[:5]
    src = Source(basis="scenario", label=scenario_words(a), reference=f["meta"]["model_version"], horizon_hours=72, as_of=f["meta"]["issuance_date"])
    text = (f"Simulation with {scenario_words(a)}: need for {worst['resource']} on day 3 " + (f"changes from {num(worst['before'])} to {num(worst['after'])} ({worst['change']:+d}%). " if worst["before"] != worst["after"] else f"stays at {num(worst['after'])}. ") +
            f"The largest gap over 72 hours would be {num(worst['short_after'])} {worst['resource']}, against {num(worst['short_before'])} without the change. "
            f"{v['zones_changed_category']} zones would move to another vulnerability level. Nothing was reserved or changed.")
    return Result(text, [Card(type="table", title="Need and gaps in the simulation", source=src, columns=[{"key": "resource", "label": "Item"}, {"key": "before", "label": "Need day 3, now", "numeric": True}, {"key": "after", "label": "Simulated", "numeric": True}, {"key": "change", "label": "Change, %", "numeric": True},
                                                                                                    {"key": "short_before", "label": "Short 72 h, now", "numeric": True}, {"key": "short_after", "label": "Simulated", "numeric": True}], rows=rows, note="Short = need that centres within 5 km cannot cover. Strong cold waves are less certain, because the model learned from synthetic demand."),
                         Card(type="table", title="Largest simulated gaps", source=src, columns=[{"key": "zone", "label": "Zone"}, {"key": "resource", "label": "Item"}, {"key": "short", "label": "Short", "numeric": True}], rows=[{"zone": zname(names[x["zone_id"]]), "resource": NAME[x["resource"]], "short": round(x["unmet_demand"])} for x in top]),
                         Card(type="metrics", title="Vulnerability", source=src, items=[{"label": "Zones that change level", "value": v["zones_changed_category"]}, {"label": "Average score now", "value": round(v["mean_baseline"], 1)}, {"label": "Simulated", "value": round(v["mean_scenario"], 1)}])],
                  [Link(label="Open simulator", to="/app/simulator")])


# ------------------------------------------------------------------------------------------------ events
NEXT = {"shelter_demand_changed": ("Check whether a revision is proposed.", "/app/reallocation"), "volunteer_cancelled": ("See which loads need a new volunteer.", "/app/assignments"), "potential_shortage": ("Review the gap before you approve anything.", "/app/digital-twin?layer=shortage"),
        "optimization_completed": ("Review the plan.", "/app/plans"), "optimization_failed": ("Check the inputs and start again.", "/app/optimization"), "reallocation_proposed": ("Compare the revision and decide.", "/app/reallocation"), "plan_failed": ("Create a new plan on current stock.", "/app/optimization"),
        "reservation_failed": ("Choose a smaller quantity or another centre.", None), "reservation_expired": ("Reserve again if the items are still needed.", None), "reservation_expiring": ("Pick up in time or let it expire.", None), "new_assignment": ("Review and claim the loads you can carry.", "/app/assignments")}


@tool("Recent events", ALL, NoArgs)
def get_recent_events(app, ctx, a) -> Result:
    """The user's latest notifications with a suggested next step: demand changes, cancellations, completed plans, deliveries."""
    items, _ = app.notifications.list(ctx.sub, 8, None)
    if not items:
        return Result("There are no events for you yet.", [], [Link(label="Open notifications", to="/app/notifications")])
    rows = []
    for i in items:
        step, to = NEXT.get(i["type"], (None, None))
        mine = to if ctx.role == COORDINATOR or to == "/app/assignments" and ctx.role == VOLUNTEER else None
        rows.append({"title": safe(i["title"], 80), "text": safe(i["body"]) + (f" Suggested next step: {step}" if step else ""), "tone": "warn" if step else "info", **({"to": mine} if mine else {})})
    todo = sum(i["type"] in NEXT for i in items)
    return Result(f"The latest event is “{rows[0]['title']}”. {todo} of the last {len(items)} events suggest a next step.", [Card(type="list", title="Latest events", source=ops_source("Your notifications"), items=rows, note="Suggested steps follow fixed rules. They are not decisions.")], [Link(label="Open notifications", to="/app/notifications")])


@tool("Relief briefing", ALL, NoArgs)
def get_relief_briefing(app, ctx, a) -> Result:
    """Today's structured briefing: situation, resource pressure, priorities, recommended actions and limitations."""
    from .briefing import build
    b = build(app, ctx)
    return Result(b.text, [c for s in b.sections for c in s.cards], b.links)


# ------------------------------------------------------------------------------------------------ proposals (drafts only)
def draft(app, ctx: Ctx, kind: str, params: dict, title: str, details: list[tuple[str, str]], effect: str) -> Action:
    act = Action(action_id=new_id("ACT"), kind=kind, title=title, details=[{"label": k, "value": v} for k, v in details], effect=effect, expires_at=in_minutes(ACTION_MINUTES))
    Tx(app.store).put({"pk": f"COPILOT#{ctx.sub}", "sk": f"ACTION#{act.action_id}", "params": params, **act.model_dump(), "correlation_id": ctx.correlation_id, "ttl": int(now().timestamp()) + 86400}).commit()
    return act


@tool("Draft a new plan", (COORDINATOR,), ProposeArgs)
def propose_optimization(app, ctx, a) -> Result:
    """Drafts an optimisation job for the user to confirm. It does not start anything. Set scenario values only for a hypothetical plan."""
    q: dict = {"strategy": a.strategy, "horizon": a.horizon}
    what = scenario_words(a) if a.changes() else ""
    if what:
        q["scenario"] = a.scenario().model_dump()
    OptimizationIn(**q)
    act = draft(app, ctx, "start_optimization", q, "Calculate a relief plan", [("Strategy", STRATEGY[a.strategy]), ("Planned period", f"{a.horizon} hours"), ("Situation", f"Simulation: {what}" if what else "Current need and stock")],
                "Starts a calculation that can take a few minutes. It reserves nothing. The finished plan still needs your approval.")
    return Result(f"I prepared a relief plan with the strategy “{STRATEGY[a.strategy]}” for {a.horizon} hours{' for the simulation' if what else ''}. Nothing has started. Confirm below to begin the calculation.", actions=[act])


@tool("Draft a plan revision", (COORDINATOR,), NoArgs)
def propose_reallocation(app, ctx, a) -> Result:
    """Drafts a check for a better version of the active plan, for the user to confirm. It does not start anything."""
    roots = app.state.active_roots()
    if not roots:
        raise NotFound("there is no active plan to revise", code="NO_ACTIVE_PLAN")
    act = draft(app, ctx, "start_reallocation", {"trigger": "operational_refresh", "reason": "Requested by a coordinator with the copilot."}, "Check for a better version of the active plan", [("Active plans", str(len(roots))), ("Based on", "Current stock, requests and volunteers")],
                "Starts a calculation. Deliveries change only if you approve the resulting proposal.")
    return Result("I prepared a check for a better version of the active plan. Nothing has started. Confirm below to begin.", actions=[act])


def confirm(app, ctx: Ctx, action_id: str) -> list[dict]:
    """Runs exactly the stored draft, with the normal role checks and job workflow. Repeating it returns the same job."""
    ctx.need(COORDINATOR)
    d = app.store.get(f"COPILOT#{ctx.sub}", f"ACTION#{action_id}")
    if not d:
        raise NotFound("unknown proposal", code="ACTION_NOT_FOUND")
    if d["expires_at"] < in_minutes(0):
        raise Conflict("this proposal has expired; ask for a new one", code="ACTION_EXPIRED")
    if d["kind"] == "start_optimization":
        b = OptimizationIn(**d["params"])
        q = b.model_dump(exclude={"scenario"}) | ({"scenario": b.scenario.engine()} if b.scenario else {})
        return [app.jobs.submit(ctx, "optimization", q, action_id, correlation_id=ctx.correlation_id)[0]]
    b2 = ReallocationIn(**d["params"])
    roots = app.state.active_roots()
    if not roots:
        raise NotFound("there is no active plan to revise", code="NO_ACTIVE_PLAN")
    return [app.optimization.request_reallocation(ctx, r["root_id"], {"type": b2.trigger}, b2.reason, key=f"{action_id}-{i}")[0] for i, r in enumerate(roots)]
