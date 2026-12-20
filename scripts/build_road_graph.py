#!/usr/bin/env python3
"""Build the routable road graph from the Part 1 OSM extract and cache the facility travel matrix.

Usage: python scripts/build_road_graph.py
"""
import json

import numpy as np

import _bootstrap  # noqa: F401
from ml.preprocessing.common import PROJECT_ROOT, setup_logging

if __name__ == "__main__":
    setup_logging()
    from ml.forecasting import ForecastEngine
    from optimization.common import load_ocfg
    from optimization.engine import OptimizationEngine
    from optimization.routing.road_graph import RoadGraph
    cfg = load_ocfg()
    out = PROJECT_ROOT / cfg["paths"]["artifacts"]
    out.mkdir(parents=True, exist_ok=True)
    g = RoadGraph.build(cfg)
    g.save(out / "road_graph.npz")
    (out / "travel_matrix.npz").unlink(missing_ok=True)
    eng = OptimizationEngine(cfg, RoadGraph.load(out / "road_graph.npz"), ForecastEngine.load(), out / "travel_matrix.npz")
    s = eng.build_snapshot()
    m = eng.matrix(s)
    n_c, n_d = len(s.centres), len(s.destinations)
    meta = {"version": cfg["version"], "graph": g.stats(), "speed_assumptions_kmh": cfg["roads"]["speed_kmh"],
            "matrix": {**m.meta, "centres": n_c, "destinations": n_d, "volunteers": len(s.volunteers),
                       "all_pairs_reachable": bool(np.isfinite(m.dist_km).all()), "snap_m_median": round(float(np.median(m.snap_m)), 1),
                       "snap_m_max": round(float(m.snap_m.max()), 1),
                       "centre_to_destination_km_mean": round(float(m.dist_km[:n_c, n_c:n_c + n_d].mean()), 2)}}
    (out / "road_graph_metadata.json").write_text(json.dumps(meta, indent=2))
    print(json.dumps(meta, indent=2))
