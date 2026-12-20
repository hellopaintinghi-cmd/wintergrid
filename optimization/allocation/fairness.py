"""Fairness and coverage metrics, computed from what a plan actually delivers."""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..common import RESOURCES
from ..schemas import PlanningSnapshot


def zone_coverage(s: PlanningSnapshot, delivered: dict[tuple[str, str], float], cfg: dict) -> pd.DataFrame:
    """Per zone × resource: need, delivered, unmet, coverage. `delivered` is keyed by (destination, resource)."""
    wvi = {z.zone_id: z.wvi for z in s.zones}
    rows = {}
    for d in s.destinations:
        for r in RESOURCES:
            a = rows.setdefault((d.zone_id, r), [0.0, 0.0])
            a[0] += d.need.get(r, 0)
            a[1] += min(delivered.get((d.destination_id, r), 0), d.need.get(r, 0))
    out = pd.DataFrame([{"zone_id": z, "resource": r, "need": n, "delivered": q, "unmet": n - q,
                         "coverage": q / n if n > 0 else 1.0, "wvi": wvi[z]} for (z, r), (n, q) in rows.items()])
    out["critical"] = out.coverage < cfg["critical_threshold"]
    return out


def gini(x) -> float:
    x = np.sort(np.asarray(x, float))
    n = len(x)
    return float((2 * np.arange(1, n + 1) - n - 1) @ x / (n * x.sum())) if x.sum() > 0 else 0.0


def zone_index(cov: pd.DataFrame, cfg: dict) -> pd.Series:
    """One coverage number per zone: the essential-weighted mean of its resource coverages."""
    w = cov.resource.map(cfg["essential_weights"])
    return (cov.coverage * w).groupby(cov.zone_id).sum() / w.groupby(cov.zone_id).sum()


def fairness_metrics(cov: pd.DataFrame, cfg: dict) -> dict:
    z = zone_index(cov, cfg)
    w = cov.resource.map(cfg["essential_weights"])
    vul = 0.5 + cov.wvi / 100
    return {"total_need": float(cov.need.sum()), "total_delivered": float(cov.delivered.sum()), "total_unmet": float(cov.unmet.sum()),
            "coverage": float(cov.delivered.sum() / max(cov.need.sum(), 1)),
            "min_zone_coverage": float(z.min()), "mean_zone_coverage": float(z.mean()),
            "coverage_disparity": float(z.max() - z.min()), "coverage_gini": gini(z),
            "min_zone_resource_coverage": float(cov.coverage.min()),
            "critical_zone_resource_pairs": int(cov.critical.sum()),
            "zones_with_critical_shortage": int(cov[cov.critical].zone_id.nunique()),
            "vulnerability_weighted_unmet": float((cov.unmet * w * vul).sum())}
