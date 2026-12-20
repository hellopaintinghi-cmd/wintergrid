"""Rule-based mode: chooses tools by keywords and answers with their own summaries. This is not generative AI and is never labelled as such.

It is used when no model is configured, when the model fails, and when its answer does not match the data.
"""
from __future__ import annotations

import re

from ..services.core import COORDINATOR, OPERATOR, SHELTER, VOLUNTEER, Ctx
from .schemas import PageContext

WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
NUM = r"(\d+(?:\.\d+)?|" + "|".join(WORDS) + ")"
SUGGEST = {
    COORDINATOR: ["Generate today's relief briefing", "Which resources are most likely to run short?", "Explain the highest-priority zones", "Simulate a severe cold wave", "Compare balanced and proportional allocation", "Why does this plan leave unmet demand?", "Review pending reallocations"],
    OPERATOR: ["What is in stock at my centre?", "Which pickups come next?", "What happened recently?"],
    SHELTER: ["How many beds are free?", "Which deliveries are on the way?", "What happened recently?"],
    VOLUNTEER: ["What is my next delivery?", "Why did I get this load?", "What happened recently?"],
}
NO_VOLUNTEER_SIM = "Volunteer numbers cannot be simulated. You can change temperature, wind, duration, stock and shelter beds."
HELP = "I could not match this question to WinterGrid data. Try one of the suggestions below."


def _n(s: str) -> float:
    return float(WORDS.get(s, s) if s in WORDS else s)


def entities(text: str, names: dict[str, str], c: PageContext) -> dict:
    """Ids, resource, horizon and scenario values named in the question; the open page fills the gaps."""
    t = text.lower()
    e: dict = {}
    if m := re.search(r"\bz ?(\d{1,2})\b|\bzone (\d{1,2})\b", t):
        e["zone_id"] = f"Z{int(m[1] or m[2]):02d}"
    else:
        for z, n in names.items():
            place = n.partition("near ")[2].replace(" (demo grid)", "").lower()
            if place and place in t:
                e["zone_id"] = z
                break
    if not e.get("zone_id") and c.zone_id and re.search(r"\b(this|here|the) (zone|area|neighbou?rhood|forecast)\b|\bhere\b", t):
        e["zone_id"] = c.zone_id
    for k, p in (("centre_id", r"\bdc ?(\d{1,2})\b"), ("shelter_id", r"\bsh ?(\d{1,2})\b")):
        if m := re.search(p, t):
            e[k] = p[2:4].upper() + f"{int(m[1]):02d}"
    if m := re.search(r"\bv ?(\d{1,3})\b", t):
        e["volunteer_id"] = f"V{int(m[1]):03d}"
    if m := re.search(r"\bPLN-[A-Za-z0-9]{4,40}\b", text):
        e["plan_id"] = m[0]
    elif c.plan_id:
        e["plan_id"] = c.plan_id
    for r, p in (("blankets", "blanket"), ("food_packages", "food|meal"), ("warm_clothing", "cloth|jacket"), ("shelter_beds", r"\bbeds?\b")):
        if re.search(p, t):
            e["resource"] = r
            break
    else:
        if c.resource and re.search(r"\bthis forecast\b", t):
            e["resource"] = c.resource
    if m := re.search(r"\b(24|48|72) ?-?h|\b(one|two|three|[123]) days?\b|\btomorrow\b", t):
        e["horizon"] = int(m[1]) if m[1] else int(_n(m[2])) * 24 if m[2] else 24
    elif c.horizon:
        e["horizon"] = c.horizon
    e["strategy"] = next((s for s, p in (("equity_first", "equity|fairest"), ("max_coverage", "max(imum)? coverage"), ("vulnerability_priority", "vulnerab")) if re.search(p, t)), "balanced")
    e["scenario"] = scenario(t)
    return e


def scenario(t: str) -> dict:
    s: dict = {}
    if m := re.search(NUM + r" ?(?:°|degrees?|deg\b|c\b)", t) or re.search(r"(?:drops?|falls?|colder|rises?|warmer)(?: by)? " + NUM, t):
        s["temperature_delta_c"] = _n(m[1]) * (1 if re.search(r"warmer|rise|increase|hotter", t) else -1)
    if re.search(r"severe cold|extreme cold", t):
        s = {"temperature_delta_c": -6.0, "duration_days": 5.0, "wind_delta_kmh": 8.0} | s
    elif not s and re.search(r"cold ?(wave|spell|snap)|gets? colder", t):
        s = {"temperature_delta_c": -3.0, "duration_days": 3.0}
    if s and (m := re.search(NUM + r"[- ]days?\b", t)):
        s["duration_days"] = _n(m[1])
    if m := re.search(NUM + r" ?(?:%|percent) (less|fewer|more) (?:stock|inventory|supplies)", t):
        s["inventory_factor"] = round(1 + (1 if m[2] == "more" else -1) * _n(m[1]) / 100, 2)
    return s


def route(text: str, ctx: Ctx, names: dict[str, str], c: PageContext) -> list[tuple[str, dict]]:
    """At most three tool calls. An empty list means the question was not understood."""
    t, e = text.lower(), entities(text, names, c)
    has = lambda p: re.search(p, t) is not None  # noqa: E731
    pick = lambda *k: {x: e[x] for x in k if e.get(x) is not None}  # noqa: E731
    recent = has(r"happen|event|news|recent|notif")
    if ctx.role != COORDINATOR:
        if has(r"brief|summary|today"):
            return [("get_relief_briefing", {})]
        if recent:
            return [("get_recent_events", {})]
        if has(r"vulnerab|\bzone\b") and e.get("zone_id"):
            return [("explain_zone", pick("zone_id"))]
        if has(r"forecast|expect.*need|demand"):
            return [("get_forecast", pick("resource", "zone_id"))]
        if ctx.role == OPERATOR and has(r"stock|invent|pick|reserv|blanket|food|cloth|centre|center|availab|\bdc"):
            return [("get_donation_inventory", pick("centre_id") | (pick("resource") if e.get("resource") != "shelter_beds" else {}))]
        if ctx.role == SHELTER and has(r"bed|deliver|request|need|capac|shelter|blanket|food|cloth|\bsh"):
            return [("get_shelter_status", pick("shelter_id"))]
        if ctx.role == VOLUNTEER and has(r"deliver|load|next|route|why|assign|task"):
            return [("get_my_deliveries", {})]
        return []
    sc = e["scenario"]
    if has(r"brief(ing)?\b|daily (report|summary)|relief summary"):
        return [("get_relief_briefing", {})]
    if has(r"\b(create|calculate|start|generate|prepare|propose|make|run)\b.*\b(plan|optimi[sz]ation|proposal)\b"):
        return [("propose_optimization", pick("strategy", "horizon") | (sc or _page_scenario(c) if sc or has("scenario|simulat") else {}))]
    if sc and not has(r"\bplan\b"):
        return [("simulate_scenario", sc)]
    if has(r"better (plan|version)|revise|replan|re-plan"):
        return [("propose_reallocation", {})]
    if has(r"realloc|plan changes?\b|revision") or (has(r"chang|moved|differ") and e.get("volunteer_id")):
        return [("get_plan_changes", pick("volunteer_id") | (pick("plan_id") if c.page == "reallocation" else {}))]
    if has(r"compar|strateg|fair|proportional|first[- ]come|fcfs|nearest|outperform"):
        return [("compare_allocation_strategies", pick("plan_id"))]
    if has(r"\bwhy\b|explain|reason|select|chos") and (e.get("centre_id") or e.get("shelter_id") or e.get("volunteer_id") or has(r"shelter|centre|volunteer|quantit")) and not has(r"unmet|uncover|vulnerab"):
        a = pick("plan_id", "centre_id", "volunteer_id", "zone_id") | ({"destination_id": e["shelter_id"]} if e.get("shelter_id") else {})
        return [("explain_allocation", a)]
    if has(r"\bplan\b|approv|unmet|uncovered|proposal"):
        return [("get_plan", pick("plan_id"))]
    if has(r"short|run out|lack|missing|additional|urgent|most needed|gap"):
        if c.scenario and _page_scenario(c):
            return [("simulate_scenario", _page_scenario(c))]
        return [("get_shortages", pick("horizon", "resource"))]
    if has(r"forecast|demand|how many.*need"):
        return [("get_forecast", pick("resource", "zone_id") | ({"weather": "live"} if has(r"\blive\b") else {}))]
    if e.get("zone_id"):
        return [("explain_zone", pick("zone_id"))]
    if has(r"priorit|vulnerab|neighbou?rhood|zones?\b|area"):
        return [("get_priority_zones", {})]
    if e.get("shelter_id") or has(r"shelter|\bbeds?\b|capacity"):
        return [("get_shelter_status", pick("shelter_id"))]
    if e.get("centre_id") or has(r"stock|invent|centre|center|blanket|food|cloth"):
        return [("get_donation_inventory", pick("centre_id") | (pick("resource") if e.get("resource") != "shelter_beds" else {}))]
    if recent:
        return [("get_recent_events", {})]
    if has(r"overview|status|situation|city|today|weather"):
        return [("get_city_overview", pick("horizon"))]
    if has(r"simulat|scenario|what if") and _page_scenario(c):
        return [("simulate_scenario", _page_scenario(c))]
    return []


def _page_scenario(c: PageContext) -> dict:
    if not c.scenario:
        return {}
    s = c.scenario
    d = {k: getattr(s, k) for k in ("temperature_delta_c", "duration_days", "wind_delta_kmh", "inventory_factor", "shelter_capacity_factor")}
    extra = set(s.additional_inventory.values())
    return d | ({"extra_units_per_item": extra.pop()} if len(extra) == 1 else {})
