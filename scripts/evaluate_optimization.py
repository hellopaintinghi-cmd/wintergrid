#!/usr/bin/env python3
"""Compare 4 baselines and 4 strategies on identical snapshots in every scenario, then write the main plan's outputs.

Usage: python scripts/evaluate_optimization.py     (about 10 minutes on a laptop CPU)
"""
import json

import pandas as pd

import _bootstrap  # noqa: F401
from ml.preprocessing.common import PROJECT_ROOT, setup_logging
from optimize_resources import write_plan

FAIR = ["min_zone_coverage", "mean_zone_coverage", "coverage_disparity", "coverage_gini", "min_zone_resource_coverage", "critical_zone_resource_pairs",
        "zones_with_critical_shortage", "vulnerability_weighted_unmet"]


def r4(o):
    return {k: r4(v) for k, v in o.items()} if isinstance(o, dict) else [r4(v) for v in o] if isinstance(o, list) else round(o, 4) if isinstance(o, float) else o


if __name__ == "__main__":
    setup_logging()
    from optimization import OptimizationEngine
    from optimization.allocation.baselines import BASELINES
    from optimization.evaluation import differences
    from optimization.simulation.scenarios import run_scenario, scenario_inputs
    eng = OptimizationEngine.load()
    out = PROJECT_ROOT / eng.cfg["paths"]["outputs"]
    out.mkdir(parents=True, exist_ok=True)
    rows, runtime, stats = [], {}, {"version": eng.cfg["version"], "scenarios": {}}
    for sc in eng.cfg["scenarios"]:
        plans = run_scenario(eng, sc)
        before = eng.coverage_before(**scenario_inputs(eng, sc)[1])
        bl = {z: c for (z, r), c in before.items() if r == "blankets"}
        for k, p in plans.items():
            flat = {a: v for a, v in p.metrics.items() if not isinstance(v, dict) and a != "runtime_seconds"}
            flat |= {f"{a[:-12]}_{r}": v for a in ("need_by_resource", "allocated_by_resource", "unmet_by_resource", "coverage_by_resource") for r, v in p.metrics[a].items()}
            rows.append({"scenario_id": sc["id"], "label": sc["label"], "method": k, "type": "baseline" if k in BASELINES else "optimised", "plan_id": p.plan_id,
                         "solver_status": p.solver["allocation_status"], "repaired": p.solver["repaired"], **flat})
            runtime[f"{sc['id']}|{k}"] = {"total_s": p.metrics["runtime_seconds"], "allocation_s": p.solver["allocation_seconds"], "routing": [i["status"] for i in p.solver["routing"]]}
        stats["scenarios"][sc["id"]] = {
            "label": sc["label"], "critical_pairs_before_part3_view": sum(c < eng.cfg["critical_threshold"] for c in before.values()),
            "critical_blanket_zones_before_part3_view": sorted(z for z, c in bl.items() if c < eng.cfg["critical_threshold"]),
            "balanced_vs_baselines_pct": {b: differences(plans["balanced"].metrics, plans[b].metrics) for b in BASELINES},
            "stress_tests": {k: eng.stress_test(plans[k]) for k in ("balanced", "equity_first", "proportional", "fcfs")},
            "unmet_reasons_balanced": pd.DataFrame(eng.explain_unmet(plans["balanced"]), columns=["unmet", "reason"]).groupby("reason").unmet.sum().astype(int).to_dict(),
            "solver_stages_balanced": [{k: v for k, v in s.items() if k != "seconds"} for s in plans["balanced"].solver["stages"]],
            "warnings": plans["balanced"].snapshot.warnings}
        if sc["id"] == "normal_winter":
            write_plan(eng, plans["balanced"], out, before)
            stats["main_plan_id"] = plans["balanced"].plan_id
        print(pd.DataFrame(rows)[lambda d: d.scenario_id == sc["id"]][["method", "coverage", "min_zone_resource_coverage", "critical_zone_resource_pairs", "road_km",
              "duty_hours", "volunteers_used", "unrouted_items", "solver_status"]].round(3).to_string(index=False), flush=True)
    df = pd.DataFrame(rows).round(4)
    df.to_csv(out / "scenario_results.csv", index=False)
    df[df.scenario_id.isin(["normal_winter", "conservative_demand"])].to_csv(out / "baseline_comparison.csv", index=False)
    df[["scenario_id", "method", "type"] + FAIR].to_csv(out / "fairness_metrics.csv", index=False)
    (out / "optimization_metrics.json").write_text(json.dumps(r4(stats), indent=2))
    (out / "runtime.json").write_text(json.dumps(runtime, indent=2))
