"""Plan metrics, baseline comparison and stress tests under alternative demand realisations."""
from __future__ import annotations

import numpy as np

from .allocation.fairness import fairness_metrics, gini, zone_coverage, zone_index
from .common import RESOURCES
from .planning import Plan


def plan_metrics(plan: Plan, cfg: dict) -> dict:
    s, A, R = plan.snapshot, plan.assignments, plan.routes
    cov = zone_coverage(s, plan.delivered(), cfg)
    avail = {r: sum(c.available(r) for c in s.centres) for r in RESOURCES}
    sent = {r: sum(a["items"].get(r, 0) for a in A) for r in RESOURCES}
    need = {r: sum(d.need.get(r, 0) for d in s.destinations) for r in RESOURCES}
    got = cov.groupby("resource").delivered.sum()
    mins = {}
    for r in R:
        mins[r["volunteer_id"]] = mins.get(r["volunteer_id"], 0) + r["end_min"] - r["start_min"]
    cap = {c.volunteer_id: c.capacity for c in plan.crews}
    peak = [max(x["load_after"] for x in r["stops"]) / cap[r["volunteer_id"]] for r in R]
    out = fairness_metrics(cov, cfg) | {
        "need_by_resource": need, "allocated_by_resource": sent,
        "unmet_by_resource": {r: int(need[r] - got.get(r, 0)) for r in RESOURCES},
        "coverage_by_resource": {r: float(got.get(r, 0) / need[r]) if need[r] else 1.0 for r in RESOURCES},
        "available_supply": avail, "inventory_utilisation": float(sum(sent.values()) / max(1, sum(avail.values()))),
        "emergency_reserve": {r: sum(c.emergency_reserve.get(r, 0) for c in s.centres) for r in RESOURCES},
        "road_km": float(sum(r["km"] for r in R)), "duty_hours": float(sum(r["end_min"] - r["start_min"] for r in R) / 60),
        "assignments": len(A), "routes": len(R), "volunteers_used": len(mins), "volunteers_eligible": len(plan.crews),
        "workload_hours_mean": float(np.mean(list(mins.values())) / 60) if mins else 0.0,
        "workload_hours_max": float(max(mins.values()) / 60) if mins else 0.0, "workload_gini": gini(list(mins.values())) if mins else 0.0,
        "mean_peak_vehicle_load": float(np.mean(peak)) if peak else 0.0,
        "km_per_100_items": float(100 * sum(r["km"] for r in R) / max(1, sum(sent.values()))),
        "mean_delivery_hour": float(np.average([a["delivery_min"] for a in A], weights=[a["load_units"] for a in A]) / 60) if A else None,
        "unrouted_shipments": len(plan.unrouted), "unrouted_items": int(sum(sum(q["items"].values()) for q in plan.unrouted)),
        "beds_needed": plan.beds["needed"], "beds_placed": plan.beds["placed"],
        "runtime_seconds": round(plan.solver["allocation_seconds"] + plan.solver["routing_seconds"], 2)}
    return out


def differences(opt: dict, base: dict) -> dict:
    """Percentage change of the optimised plan against a baseline (None when the baseline is zero)."""
    keys = ["total_delivered", "total_unmet", "coverage", "min_zone_coverage", "mean_zone_coverage", "coverage_disparity",
            "critical_zone_resource_pairs", "vulnerability_weighted_unmet", "road_km", "duty_hours", "volunteers_used"]
    return {k: (round(100 * (opt[k] - base[k]) / abs(base[k]), 1) if base[k] else None) for k in keys}


def stress_test(plan: Plan, cfg: dict, n: int = 500, common: float = 0.5, seed: int = 42) -> dict:
    """Coverage if real demand differs from the planned demand.

    Split-normal draws around the central forecast using the P10/P90 spread, with a shared city-wide component
    (`common` = assumed correlation). These are simulated stress tests, not a calibrated joint distribution.
    """
    zs, got = plan.snapshot.zones, zone_coverage(plan.snapshot, plan.delivered(), cfg).set_index(["zone_id", "resource"]).delivered
    keys = [(z, r) for z in zs for r in RESOURCES]
    lo, mid, up = (np.array([z.demand[r][k] for z, r in keys]) for k in ("lower", "central", "upper"))
    g = np.array([got[z.zone_id, r] for z, r in keys])

    def score(d):
        cov = np.where(d > 0, np.minimum(g, d) / np.maximum(d, 1e-9), 1.0)
        return float(np.minimum(g, d).sum() / d.sum()), float(cov.min()), int((cov < cfg["critical_threshold"]).sum())

    rng = np.random.default_rng(seed)
    e = np.sqrt(common) * rng.standard_normal((n, 1)) + np.sqrt(1 - common) * rng.standard_normal((n, len(keys)))
    draws = np.maximum(0, mid + np.where(e > 0, (up - mid), (mid - lo)) * e / 1.2816)
    sims = np.array([score(d) for d in draws])
    named = {k: dict(zip(("coverage", "min_zone_resource_coverage", "critical_pairs"), score(v)))
             for k, v in {"lower": lo, "expected": mid, "upper": up, "surge_+25%": mid * 1.25, "surge_+50%": mid * 1.5}.items()}
    return {"realisations": named, "simulated": {"n": n, "coverage_mean": float(sims[:, 0].mean()), "coverage_p10": float(np.quantile(sims[:, 0], .1)),
                                                 "critical_pairs_mean": float(sims[:, 2].mean())},
            "note": "simulated demand realisations with assumed correlation, not calibrated probabilities"}


__all__ = ["plan_metrics", "differences", "stress_test", "zone_coverage", "zone_index"]
