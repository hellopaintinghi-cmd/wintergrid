"""Loads the synthetic demonstration data (Part 1 CSVs) and demo users into an EMPTY table."""
from __future__ import annotations

import pandas as pd

from .config import ROOT
from .container import App
from .services import inventory as INV
from .services.core import ROLES, iso
from .services.shelters import request_item

DATA = ROOT / "data/processed"
DAYS = 3                                       # food requirement is per day; blankets and clothing are one-off


def user_item(sub: str, role: str, entity: str = "", name: str = "") -> dict:
    if role not in ROLES:
        raise ValueError(f"role must be one of {ROLES}")
    link = {"centre_operator": "centre_id", "shelter_manager": "shelter_id", "volunteer": "volunteer_id"}.get(role)
    if link and not entity:
        raise ValueError(f"{role} needs a linked {link}")
    return {"pk": f"USER#{sub}", "sk": "PROFILE", "g1pk": f"USERS#{role}", "g1sk": f"{entity}#{sub}" if link else f"#{sub}", "sub": sub, "role": role,
            "org_id": f"ORG-{entity}" if role in ("centre_operator", "shelter_manager") else "ORG-NGO", "display_name": name or sub, "status": "active", "created_at": iso(), **({link: entity} if link else {})}


def _row(type_: str, id_: str, d: dict) -> dict:
    d = {k: (v.item() if hasattr(v, "item") else v) for k, v in d.items() if v == v}
    return {"pk": f"{type_}#{id_}", "sk": "META", "g1pk": f"TYPE#{type_}", "g1sk": id_, "version": 1, "updated_at": iso(), "data_type": "synthetic", **d}


def build(resources: tuple, demo_users: bool = True) -> list[dict]:
    out = []
    for r in pd.read_csv(DATA / "resource_inventory.csv").to_dict("records"):
        c = r["centre_id"]
        out.append(_row("CENTRE", c, {"org_id": f"ORG-{c}", **{k: r[k] for k in ("centre_id", "centre_name", "zone_id", "latitude", "longitude", "storage_capacity_units", "vehicle_count",
                                                                                "vehicle_capacity_units", "operating_hours")}}))
        out += [INV.new_item(c, x, int(r.get(f"{x}_stock", 0)), f"ORG-{c}") for x in resources]
        out += [user_item(f"dev-operator-{c}", "centre_operator", c, f"Demo operator {c}")] if demo_users else []
    for r in pd.read_csv(DATA / "shelters.csv").to_dict("records"):
        s = r["shelter_id"]
        sh = _row("SHELTER", s, {"org_id": f"ORG-{s}", "operating_status": "open", **{k: r[k] for k in ("shelter_id", "shelter_name", "zone_id", "latitude", "longitude", "capacity_beds", "current_occupancy",
                                                                                                        "opening_time", "closing_time", "is_24x7", "has_heating")}})
        out.append(sh)
        for x, n in (("blankets", r["blankets_required"]), ("food_packages", r["food_packages_required_daily"] * DAYS), ("warm_clothing", r["warm_clothing_required"])):
            if int(n) > 0 and x in resources:
                out.append(request_item(sh, x, int(n), "normal", None, "seed", f"REQ-{s}-seed-{x}", data_type="synthetic"))
        out += [user_item(f"dev-shelter-{s}", "shelter_manager", s, f"Demo manager {s}")] if demo_users else []
    for r in pd.read_csv(DATA / "volunteers.csv").to_dict("records"):
        v = r["volunteer_id"]
        out.append(_row("VOLUNTEER", v, {"status": r["assignment_status"], "claim_seq": 0, "active": [], "vehicle_type": r["vehicle_type"] if isinstance(r["vehicle_type"], str) else "none",
                                         **{k: r[k] for k in ("volunteer_id", "home_zone_id", "latitude", "longitude", "availability", "available_hours_per_week", "vehicle_capacity_units")}}))
        out += [user_item(f"dev-volunteer-{v}", "volunteer", v, f"Demo volunteer {v}")] if demo_users else []
    if demo_users:
        out += [user_item(f"dev-coordinator-{i}", "coordinator", name=f"Demo coordinator {i}") for i in (1, 2)]
    # Centres last: a table with centres is completely seeded, and an interrupted run can simply be repeated (ids are fixed).
    return sorted(out, key=lambda i: i["pk"].startswith("CENTRE#") and i["sk"] == "META")


def seed(app: App, demo_users: bool = True) -> int:
    if next(app.store.query_all("TYPE#CENTRE", index="g1"), None):
        raise RuntimeError("the table already contains data; seeding would overwrite operations")
    items = build(app.cfg.resources, demo_users)
    app.store.put_many(items)
    return len(items)
