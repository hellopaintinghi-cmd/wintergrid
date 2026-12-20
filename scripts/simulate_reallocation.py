#!/usr/bin/env python3
"""Simulate replanning after hypothetical events and write reallocation_events.json.

Usage: python scripts/simulate_reallocation.py                       (nine demonstration events)
       python scripts/simulate_reallocation.py --event '{"type": "volunteer_cancelled", "volunteer_id": "V002", "at": "D1 12:00"}'
"""
import argparse
import json

import _bootstrap  # noqa: F401
from ml.preprocessing.common import PROJECT_ROOT, setup_logging

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--event", default=None)
    ap.add_argument("--strategy", default="balanced")
    a = ap.parse_args()
    setup_logging()
    from optimization import OptimizationEngine
    from optimization.simulation.scenarios import demo_events, scenario_inputs
    eng = OptimizationEngine.load()
    plan = eng.optimize(strategy=a.strategy, scenario_id="normal_winter")
    if a.event:
        print(json.dumps(eng.change_summary(eng.reoptimize(plan, json.loads(a.event))), indent=2))
        raise SystemExit
    res = [{"context": "normal_winter", **eng.change_summary(eng.reoptimize(plan, e))} for e in demo_events(eng, plan)]
    # Relief surge where stock is actually scarce: 500 extra blankets during the severe cold wave.
    cold = next(s for s in eng.cfg["scenarios"] if s["id"] == "severe_cold_wave")
    scarce = eng.optimize(strategy=a.strategy, snapshot=eng.build_snapshot(**scenario_inputs(eng, cold)[0]))
    ev = {"type": "donation_to_centre", "centre_id": "DC10", "quantities": {"blankets": 500}, "at": "D1 12:00"}
    surge = eng.change_summary(eng.reoptimize(scarce, ev))
    # Control: the same replan without a real donation. Only the difference may be credited to the 500 blankets.
    control = eng.change_summary(eng.reoptimize(scarce, {**ev, "quantities": {"blankets": 0}}))
    surge |= {"control_delivered_change_without_donation": control["delivered_change"],
              "delivered_change_attributable_to_donation": surge["delivered_change"] - control["delivered_change"]}
    res.append({"context": "severe_cold_wave", **surge})
    out = PROJECT_ROOT / eng.cfg["paths"]["outputs"]
    out.mkdir(parents=True, exist_ok=True)
    drop = ("replan_seconds",)
    (out / "reallocation_events.json").write_text(json.dumps([{k: v for k, v in r.items() if k not in drop} for r in res], indent=2))
    print("donation effect net of control:", surge["delivered_change_attributable_to_donation"], "items")
    for r in res:
        print(f"{r['context']:17s} {r['event']['type']:26s} unchanged {r['unchanged']:3d} modified {r['modified']:3d} cancelled {r['cancelled']:3d} "
              f"new {r['new']:3d} confirm {len(r['requires_confirmation'])} | unmet {r['unmet_before']:.0f} -> {r['unmet_after']:.0f} | km {r['road_km_change']:+.0f} | {r['replan_seconds']}s")
