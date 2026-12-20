"""Directed road graph from the Part 1 OpenStreetMap extract.

The extract has way geometries and tags but no node ids. In OSM two ways are connected only if they share a
node, and a shared node has identical coordinates in both. Vertices are therefore joined ONLY on exact
coordinate equality (1e-7 degrees); geometric crossings without a shared vertex (bridges, tunnels,
flyovers) stay unconnected. One-way and access tags are respected. Travel times use ASSUMED speeds.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import networkx as nx
import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components, dijkstra
from scipy.spatial import cKDTree

from ml.preprocessing.common import PROJECT_ROOT, haversine_km

RAW = PROJECT_ROOT / "data/raw/osm_prayagraj_overpass.json"
BLOCKED = {"no", "private"}


def _speed(tags: dict, speeds: dict) -> float:
    hw = tags["highway"]
    v = speeds["link"] if hw.endswith("_link") else speeds.get(hw, speeds["residential"])
    try:
        v = min(v, float(tags.get("maxspeed", v)))
    except ValueError:
        pass
    return float(v)


def _directions(tags: dict) -> tuple[bool, bool]:
    ow = tags.get("oneway")
    if ow in ("-1", "reverse"):
        return False, True
    if ow in ("yes", "1", "true") or (ow is None and tags.get("junction") == "roundabout"):
        return True, False
    return True, True


@dataclass
class RoadGraph:
    lat: np.ndarray
    lon: np.ndarray
    u: np.ndarray
    v: np.ndarray
    length_m: np.ndarray
    time_s: np.ndarray
    osm_id: np.ndarray
    meta: dict = field(default_factory=dict)

    def __post_init__(self):
        n = len(self.lat)
        key = self.u.astype(np.int64) * n + self.v
        order = np.lexsort((self.length_m, self.time_s, key))        # fastest parallel edge first
        _, first = np.unique(key[order], return_index=True)
        keep = order[first]
        self._key, self._elen, self._eosm = key[keep], self.length_m[keep], self.osm_id[keep]
        self.csr = csr_matrix((self.time_s[keep], (self.u[keep], self.v[keep])), shape=(n, n))
        self.csr_len = csr_matrix((self.length_m[keep], (self.u[keep], self.v[keep])), shape=(n, n))
        _, lab = connected_components(self.csr, directed=True, connection="strong")
        self.main = lab == np.bincount(lab).argmax() if len(lab) else np.zeros(0, bool)
        self._trees: dict[int, tuple] = {}

    # ------------------------------------------------------------------ construction
    @classmethod
    def from_ways(cls, ways: list[dict], speeds: dict) -> "RoadGraph":
        idx: dict[tuple, int] = {}
        U, V, W, H, skipped = [], [], [], [], 0
        for w in ways:
            t = w.get("tags", {})
            if any(t.get(k) in BLOCKED for k in ("access", "motor_vehicle", "motorcar")):
                skipped += 1
                continue
            fwd, back = _directions(t)
            spd = _speed(t, speeds)
            ids = [idx.setdefault((p["lat"], p["lon"]), len(idx)) for p in w["geometry"]]
            for a, b in zip(ids, ids[1:]):
                if a == b:
                    continue
                if fwd:
                    U.append(a); V.append(b); W.append(w["id"]); H.append(spd)
                if back:
                    U.append(b); V.append(a); W.append(w["id"]); H.append(spd)
        xy = np.array(list(idx), dtype=float).reshape(-1, 2)
        u, v = np.array(U, dtype=np.int32), np.array(V, dtype=np.int32)
        lat, lon = xy[:, 0], xy[:, 1]
        L = haversine_km(lat[u], lon[u], lat[v], lon[v]) * 1000
        g = cls(lat, lon, u, v, L, np.maximum(L / (np.array(H) / 3.6), 1e-3), np.array(W, dtype=np.int64))
        g.meta = {"ways_used": len(ways) - skipped, "ways_excluded_by_access": skipped}
        return g

    @classmethod
    def build(cls, cfg: dict, raw: Path = RAW) -> "RoadGraph":
        o = json.loads(Path(raw).read_text())
        g = cls.from_ways([e for e in o["elements"] if e["type"] == "way"], cfg["roads"]["speed_kmh"])
        g.meta |= {"osm_timestamp": (o.get("osm3s") or {}).get("timestamp_osm_base")}
        return g

    def stats(self) -> dict:
        n, lab = connected_components(self.csr, directed=True, connection="strong")
        wc, _ = connected_components(self.csr, directed=False)
        sizes = np.sort(np.bincount(lab))[::-1]
        return {"nodes": len(self.lat), "directed_edges": len(self.u), "unique_ways": int(len(np.unique(self.osm_id))),
                "strong_components": int(n), "weak_components": int(wc), "largest_strong_component": int(sizes[0]),
                "share_in_largest": round(float(sizes[0] / len(self.lat)), 4),
                "directed_length_km": round(float(self.length_m.sum() / 1000), 1), **self.meta}

    def to_networkx(self) -> nx.DiGraph:
        g = nx.DiGraph()
        g.add_nodes_from((i, {"lat": float(a), "lon": float(b)}) for i, (a, b) in enumerate(zip(self.lat, self.lon)))
        n = len(self.lat)
        coo_t = np.asarray(self.csr[self._key // n, self._key % n]).ravel()
        g.add_weighted_edges_from(zip((self._key // n).tolist(), (self._key % n).tolist(), coo_t.tolist()), weight="time_s")
        for k, length in zip(self._key, self._elen):
            g[int(k // n)][int(k % n)]["length_m"] = float(length)
        return g

    def save(self, path: Path) -> None:
        np.savez_compressed(path, lat=self.lat, lon=self.lon, u=self.u, v=self.v, length_m=self.length_m.astype(np.float32),
                            time_s=self.time_s.astype(np.float32), osm_id=self.osm_id, meta=json.dumps(self.meta))

    @classmethod
    def load(cls, path: Path) -> "RoadGraph":
        z = np.load(path)
        return cls(z["lat"], z["lon"], z["u"], z["v"], z["length_m"].astype(float), z["time_s"].astype(float),
                   z["osm_id"], json.loads(str(z["meta"])))

    def without(self, osm_ids) -> "RoadGraph":
        """A NEW graph with the given OSM ways closed (the original is unchanged)."""
        keep = ~np.isin(self.osm_id, np.asarray(list(osm_ids), dtype=np.int64))
        g = RoadGraph(self.lat, self.lon, self.u[keep], self.v[keep], self.length_m[keep], self.time_s[keep],
                      self.osm_id[keep], dict(self.meta, closed_ways=sorted(int(i) for i in osm_ids)))
        return g

    # ------------------------------------------------------------------ snapping & search
    def snap(self, lat, lon) -> tuple[np.ndarray, np.ndarray]:
        """Nearest vertex inside the largest strongly connected component; returns (node, distance in m)."""
        cand = np.flatnonzero(self.main)
        k = np.cos(np.radians(self.lat.mean()))
        tree = cKDTree(np.c_[self.lat[cand], self.lon[cand] * k])
        lat, lon = np.atleast_1d(np.asarray(lat, float)), np.atleast_1d(np.asarray(lon, float))
        _, i = tree.query(np.c_[lat, lon * k])
        node = cand[i]
        return node, haversine_km(lat, lon, self.lat[node], self.lon[node]) * 1000

    def edge_lookup(self, a: np.ndarray, b: np.ndarray) -> np.ndarray:
        return np.searchsorted(self._key, a.astype(np.int64) * len(self.lat) + b)

    def tree(self, source: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Dijkstra from `source` by travel time: (time_s, length_m along that path, predecessor)."""
        source = int(source)
        if source not in self._trees:
            t, pred = dijkstra(self.csr, directed=True, indices=source, return_predecessors=True)
            par = np.where(pred < 0, source, pred).astype(np.int64)
            acc = np.zeros(len(t))
            has = np.flatnonzero(pred >= 0)
            acc[has] = self._elen[self.edge_lookup(par[has], has)]
            jump = par.copy()
            while (jump != source).any():                            # pointer doubling along the tree
                acc = acc + acc[jump]
                jump = jump[jump]
            acc[~np.isfinite(t)] = np.inf
            self._trees[source] = (t, acc, pred)
            if len(self._trees) > 80:
                self._trees.pop(next(iter(self._trees)))
        return self._trees[source]
