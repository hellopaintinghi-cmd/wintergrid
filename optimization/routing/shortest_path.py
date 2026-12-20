"""Shortest (fastest) road paths with geometry."""
from __future__ import annotations

import numpy as np

from .road_graph import RoadGraph


class UnreachableError(RuntimeError):
    """No road path exists. Never replaced by a straight line."""


def shortest_path(g: RoadGraph, source: int, target: int) -> dict:
    t, length, pred = g.tree(source)
    if not np.isfinite(t[target]):
        raise UnreachableError(f"no road path from node {source} to {target}")
    nodes = [int(target)]
    while nodes[-1] != source:
        nodes.append(int(pred[nodes[-1]]))
    nodes.reverse()
    a = np.array(nodes)
    ways = g._eosm[g.edge_lookup(a[:-1], a[1:])] if len(a) > 1 else np.array([], dtype=int)
    return {"nodes": nodes, "time_min": float(t[target] / 60), "distance_km": float(length[target] / 1000),
            "coordinates": [[round(float(g.lon[i]), 7), round(float(g.lat[i]), 7)] for i in nodes],
            "osm_ways": list(dict.fromkeys(int(w) for w in ways))}
