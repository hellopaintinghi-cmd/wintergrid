"""Daily relief briefing. Built by fixed rules from the same tools the copilot uses, so it costs nothing and cannot invent a number."""
from __future__ import annotations

from ..services.core import COORDINATOR, OPERATOR, SHELTER, Ctx, iso
from . import tools as T
from .schemas import BriefingOut, BriefingSection, Card


def build(app, ctx: Ctx) -> BriefingOut:
    sections, links = _city(app, ctx) if ctx.role == COORDINATOR else _own(app, ctx)
    text = "\n\n".join(f"{i}. {s.title}\n{s.text}" for i, s in enumerate(sections, 1))
    return BriefingOut(title="Relief briefing" if ctx.role == COORDINATOR else "My briefing", generated_at=iso(), sections=sections, links=links, text=text)


def _own(app, ctx: Ctx):
    fn = T.get_donation_inventory if ctx.role == OPERATOR else T.get_shelter_status if ctx.role == SHELTER else T.get_my_deliveries
    tool = T.TOOLS[fn.__name__]
    a, e = fn(app, ctx, tool.args()), T.get_recent_events(app, ctx, T.NoArgs())
    return [BriefingSection(title="Situation", text=a.summary, cards=a.cards), BriefingSection(title="Latest events", text=e.summary, cards=e.cards),
            BriefingSection(title="Important limitations", text="Stock, requests and people in this demonstration are synthetic.")], a.links


def _city(app, ctx: Ctx):
    ai = app.intelligence
    last = ai.history("blankets", None, 7)["days"][-1]
    sig = [ai.explain_forecast("Z01", h, "blankets", None)["weather_signals"]["fc_temp_min_c"] for h in (24, 48, 72)]
    ov, sh = T.get_city_overview(app, ctx, T.HorizonArgs()), T.get_shortages(app, ctx, T.ShortageArgs())
    top, beds = T.get_priority_zones(app, ctx, T.TopArgs(limit=3)), T.get_shelter_status(app, ctx, T.ShelterArgs())
    stock, change = T.get_donation_inventory(app, ctx, T.CentreArgs()), T.get_plan_changes(app, ctx, T.ChangeArgs())
    src = T.forecast_source(app, 72, "Measured minimum on the demo date; the forecast is simulated")
    weather = Card(type="metrics", title="Minimum temperature", source=src, items=[{"label": f"Measured {last['date']}", "value": last["temp_min_c"], "unit": "°C"}, *({"label": f"Forecast {h} h", "value": round(t, 1), "unit": "°C"} for h, t in zip((24, 48, 72), sig))])
    loads = app.state.current()
    n = T.counts(loads)
    road, waiting = sum(n.get(s, 0) for s in T.MOVING), n.get("available", 0)
    deliveries = f"{T.num(waiting)} loads wait for a volunteer, {T.num(n.get('claimed', 0))} are claimed and {T.num(road)} are picked up or on the road." if loads else "No delivery is under way, because no plan is active."
    acts = _actions(app, n)
    return [
        BriefingSection(title="Situation overview", text=f"The demo date is {last['date']}, with a measured minimum of {last['temp_min_c']} °C. The simulated forecast expects minimums of {T.listed([f'{t:.1f} °C' for t in sig])} on the next three days. {beds.summary}", cards=[weather]),
        BriefingSection(title="Expected resource pressure", text=sh.summary, cards=[sh.cards[0]]),
        BriefingSection(title="Operational priorities", text=f"{top.summary} {stock.summary} {deliveries} {change.summary}", cards=[top.cards[0], T.load_card(loads)]),
        BriefingSection(title="Recommended actions", text=" ".join(f"{i}) {a['title']}." for i, a in enumerate(acts, 1)), cards=[Card(type="list", title="For a coordinator to decide", source=T.ops_source("Fixed rules on current data"), items=acts, note="Recommendations, not decisions.")]),
        BriefingSection(title="Important limitations", text=_limits(app)),
    ], [*ov.links, *sh.links]


def _actions(app, n: dict) -> list[dict]:
    out, roots = [], app.state.active_roots()
    for p in T.plans(app, "reallocation", "pending_approval")[:2]:
        out.append({"title": "Review a plan change", "text": T.safe(p.get("reason"), 200), "to": f"/app/reallocation?id={p['plan_id']}", "tone": "warn"})
    todo = [p for p in T.plans(app, status="pending_approval") if not p.get("hypothetical")]
    if todo and not roots:
        p = todo[0]
        old = bool(app.plans.staleness(p))
        out.append({"title": "Replace an outdated proposal" if old else "Review the open plan", "text": f"{p['plan_id']} {'no longer matches current stock or requests' if old else 'meets ' + str(T.pc(p['summary']['coverage'])) + '% of the planned need and waits for approval'}.",
                    "to": "/app/optimization" if old else f"/app/plans/{p['plan_id']}", "tone": "warn"})
    elif not roots:
        out.append({"title": "Create a relief plan", "text": "No plan is active, and nearby stock does not cover the expected need.", "to": "/app/optimization", "tone": "warn"})
    if n.get("available"):
        out.append({"title": "Find volunteers for open loads", "text": f"{n['available']} loads are not claimed yet.", "to": "/app/assignments", "tone": "info"})
    s = T.short_rows(app, 72)["summary"]["3d|shelter_beds"]
    if s["zones_critical"]:
        out.append({"title": "Check shelter capacity", "text": f"{int(s['zones_critical'])} zones have a critical gap in nearby beds within 72 hours. A relief plan cannot create beds.", "to": "/app/shelters", "tone": "warn"})
    return out or [{"title": "Keep watching", "text": "No open decision was found.", "tone": "ok"}]


def _limits(app) -> str:
    f = app.intelligence.forecasts()["forecasts"]
    odd = sum(bool(x["ood_flag"]) for x in f)
    return ("People, stock and recorded demand are synthetic, so these numbers are no measure of real need. Zones are a demonstration grid. Forecasts are uncertain: see the cautious column. "
            + (f"{odd} forecasts lie outside the conditions the model was trained on." if odd else "No forecast lies outside the conditions the model was trained on."))

