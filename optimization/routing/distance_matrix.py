"""Cached road distance / travel-time matrix between all facilities and volunteer start points."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from ..common import stable_hash
from .road_graph import RoadGraph


@dataclass
class TravelMatrix:
    ids: list[str]
    node: np.ndarray
    snap_m: np.ndarray
    dist_km: np.ndarray
    time_min: np.ndarray
    meta: dict = field(default_factory=dict)

    def __post_init__(self):
        self.pos = {k: i for i, k in enumerate(self.ids)}

    def km(self, a: str, b: str) -> float:
        return float(self.dist_km[self.pos[a], self.pos[b]])

    def minutes(self, a: str, b: str) -> float:
        return float(self.time_min[self.pos[a], self.pos[b]])

    @classmethod
    def compute(cls, g: RoadGraph, points: list[dict], cfg: dict) -> "TravelMatrix":
        """points: [{id, latitude, longitude}]. Points farther than snap_max_m from a road are unroutable (inf)."""
        node, snap = g.snap([p["latitude"] for p in points], [p["longitude"] for p in points])
        n = len(points)
        D, T = np.full((n, n), np.inf), np.full((n, n), np.inf)
        ok = snap <= cfg["roads"]["snap_max_m"]
        for s in np.unique(node[ok]):
            t, length, _ = g.tree(int(s))
            for i in np.flatnonzero((node == s) & ok):
                T[i, ok] = t[node[ok]] / 60
                D[i, ok] = length[node[ok]] / 1000
        np.fill_diagonal(D, 0)
        np.fill_diagonal(T, 0)
        warn = cfg["roads"]["snap_warning_m"]
        meta = {"key": matrix_key(points, cfg, g), "n_points": n, "unroutable": [p["id"] for p, o in zip(points, ok) if not o],
                "approximate_snap": {p["id"]: round(float(s), 1) for p, s in zip(points, snap) if s > warn},
                "travel_time_basis": "assumed road-type speeds, no live traffic"}
        return cls([p["id"] for p in points], node, snap, D, T, meta)

    def save(self, path: Path) -> None:
        np.savez_compressed(path, ids=np.array(self.ids), node=self.node, snap_m=self.snap_m, dist_km=self.dist_km,
                            time_min=self.time_min, meta=json.dumps(self.meta))

    @classmethod
    def load(cls, path: Path) -> "TravelMatrix":
        z = np.load(path)
        return cls([str(i) for i in z["ids"]], z["node"], z["snap_m"], z["dist_km"], z["time_min"], json.loads(str(z["meta"])))


def matrix_key(points: list[dict], cfg: dict, g: RoadGraph) -> str:
    return stable_hash([[(p["id"], round(p["latitude"], 6), round(p["longitude"], 6)) for p in points], cfg["roads"],
                        len(g.lat), len(g.u), g.meta.get("closed_ways")])


def get_matrix(g: RoadGraph, points: list[dict], cfg: dict, cache: Path | None) -> TravelMatrix:
    """Return the cached matrix if its key matches these points/graph/speeds, else compute (and cache) it."""
    key = matrix_key(points, cfg, g)
    if cache and cache.exists():
        m = TravelMatrix.load(cache)
        if m.meta.get("key") == key:
            return m
    m = TravelMatrix.compute(g, points, cfg)
    if cache:
        cache.parent.mkdir(parents=True, exist_ok=True)
        m.save(cache)
    return m
