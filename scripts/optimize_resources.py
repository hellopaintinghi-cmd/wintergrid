#!/usr/bin/env python3
"""Create one relief plan and write its tables and GeoJSON layers to data/processed/optimization/.

Usage: python scripts/optimize_resources.py [--strategy balanced] [--horizon 72] [--demand-mode expected] [--issuance YYYY-MM-DD]
"""
import argparse
import json

import pandas as pd

import _bootstrap  # noqa: F401
from ml.preprocessing.common import PROJECT_ROOT, setup_logging


def write_plan(eng, plan, out, before=None) -> None:
    A = pd.DataFrame(eng.get_assignment_details(plan))
    A["explanation"] = A.explanation.map(lambda e: " ".join(e[k] for k in ("summary", "destination_reason", "centre_reason", "volunteer_reason")))
    items = pd.DataFrame(list(A["items"]))
    flat = pd.concat([A.drop(columns=["items"]), items], axis=1)
    flat.to_csv(out / "volunteer_assignments.csv", index=False)
    lanes = flat.groupby(["centre_id", "destination_id", "zone_id"]).agg(blankets=("blankets", "sum"), food_packages=("food_packages", "sum"),
                                                                           warm_clothing=("warm_clothing", "sum"), shipments=("shipment_id", "count"),
                                                                           direct_road_km=("direct_road_km", "first")).reset_index()
    lanes.assign(plan_id=plan.plan_id, strategy=plan.strategy, status="proposed").to_csv(out / "allocation_plan.csv", index=False)
    pd.DataFrame([{"plan_id": plan.plan_id, "volunteer_id": r["volunteer_id"], "vehicle": r["vehicle"], "day": r["day"], "date": r["date"],
                   "start_min": r["start_min"], "end_min": r["end_min"], "duty_hours": round((r["end_min"] - r["start_min"]) / 60, 2), "road_km": r["km"],
                   "shipments": len(r["stops"]) // 2, "max_load_units": max(x["load_after"] for x in r["stops"]),
                   "stops": " > ".join([r["start"]] + [x["location"] for x in r["stops"]] + [r["end"]])} for r in plan.routes]).to_csv(out / "route_summary.csv", index=False)
    pd.DataFrame(eng.explain_unmet(plan), columns=["zone_id", "resource", "unmet", "coverage", "critical", "reason"]).to_csv(out / "remaining_shortages.csv", index=False)
    (out / "shelter_bed_placement.json").write_text(json.dumps(plan.beds, indent=2))
    (out / "plan.json").write_text(json.dumps(plan.to_dict(include_snapshot=True)))
    eng.export_geojson(plan, out, before)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--strategy", default="balanced")
    ap.add_argument("--horizon", type=int, default=72)
    ap.add_argument("--demand-mode", default="expected")
    ap.add_argument("--issuance", default=None)
    a = ap.parse_args()
    setup_logging()
    from optimization import OptimizationEngine
    eng = OptimizationEngine.load()
    plan = eng.optimize(a.horizon, a.strategy, a.demand_mode, issuance_date=a.issuance,
                        scenario_id="normal_winter" if a.demand_mode == "expected" and not a.issuance else "custom")
    out = PROJECT_ROOT / eng.cfg["paths"]["outputs"]
    out.mkdir(parents=True, exist_ok=True)
    write_plan(eng, plan, out)
    print(json.dumps({"plan_id": plan.plan_id, "solver": plan.solver["allocation_status"], "metrics": plan.metrics}, indent=2))
