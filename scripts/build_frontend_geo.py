"""Builds the small offline map files for the frontend from OpenStreetMap extracts (ODbL) and Part 1-4 outputs.

    python scripts/build_frontend_geo.py            # writes frontend/public/geo/*.json
    python scripts/build_frontend_geo.py --refresh  # downloads the river outlines again (Overpass)
"""
from __future__ import annotations

import json
import sys
import urllib.parse
import urllib.request
from pathlib import Path

from shapely.geometry import LineString, MultiPolygon, Polygon, box, mapping, shape
from shapely.ops import linemerge, polygonize, unary_union

ROOT = Path(__file__).resolve().parents[1]
OUT, WATER = ROOT / "frontend/public/geo", ROOT / "data/raw/osm_prayagraj_water.json"
VIEW = box(81.72, 25.36, 82.0, 25.54)
B = "25.36,81.72,25.56,81.98"
Q = f'[out:json][timeout:90];(way["natural"="water"]({B});relation["natural"="water"]({B});way["waterway"="river"]({B});node["place"~"suburb|neighbourhood|town|city"]({B}););out geom;'


def rnd(g, n=5):
    if isinstance(g, (list, tuple)):
        return [rnd(x, n) for x in g] if g and isinstance(g[0], (list, tuple)) else [round(x, n) for x in g]
    return g


def feat(geom, **p) -> dict:
    m = mapping(geom)
    return {"type": "Feature", "properties": p, "geometry": {"type": m["type"], "coordinates": rnd(m["coordinates"])}}


def write(name: str, feats: list) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(json.dumps({"type": "FeatureCollection", "features": feats}, separators=(",", ":"), ensure_ascii=False))
    print(f"{name}: {len(feats)} features, {(OUT / name).stat().st_size / 1024:.0f} KB")


if __name__ == "__main__":
    if "--refresh" in sys.argv:
        req = urllib.request.Request("https://overpass-api.de/api/interpreter", urllib.parse.urlencode({"data": Q}).encode(), {"User-Agent": "wintergrid-build"})
        WATER.write_bytes(urllib.request.urlopen(req, timeout=120).read())
    osm = json.loads(WATER.read_text())["elements"]
    line = lambda g: LineString([(p["lon"], p["lat"]) for p in g])  # noqa: E731
    polys, places = [], []
    for e in osm:
        t = e.get("tags", {})
        if e["type"] == "way" and t.get("natural") == "water" and len(e["geometry"]) > 3:
            polys.append(Polygon([(p["lon"], p["lat"]) for p in e["geometry"]]).buffer(0))
        elif e["type"] == "relation":
            rings = {}
            for r in ("outer", "inner"):
                parts = [line(m["geometry"]) for m in e["members"] if m["type"] == "way" and m.get("role") == r and len(m.get("geometry", [])) > 1]
                rings[r] = list(polygonize(linemerge(parts) if len(parts) > 1 else parts))
            polys.append(unary_union(rings["outer"]).difference(unary_union(rings["inner"])))
        elif e["type"] == "node" and "place" in t and (t.get("name:en") or t.get("name", "")).isascii():
            places.append((t["place"], t.get("name:en") or t["name"], e["lon"], e["lat"]))
    water = unary_union([p for p in polys if not p.is_empty]).intersection(VIEW).simplify(0.0002)
    water = MultiPolygon([p for p in getattr(water, "geoms", [water]) if p.geom_type == "Polygon" and p.area > 2e-6])
    write("water.json", [feat(water)])
    by: dict = {}
    for f in json.loads((ROOT / "data/processed/road_network.geojson").read_text())["features"]:
        h = f["properties"]["highway"].removesuffix("_link")
        if h in ("trunk", "primary", "secondary", "tertiary"):
            by.setdefault(h, []).append(shape(f["geometry"]))
    write("roads.json", [feat(linemerge(g).simplify(0.00008), rank=h) for h, g in by.items()])
    write("places.json", [{"type": "Feature", "properties": {"kind": k, "name": n}, "geometry": {"type": "Point", "coordinates": [round(x, 5), round(y, 5)]}} for k, n, x, y in places])
    # Landing page illustration: real zone grid and a few planned routes from the stored Part 4 plan (synthetic demand).
    v = {f["properties"]["zone_id"]: f["properties"] for f in json.loads((ROOT / "data/processed/vulnerability/vulnerability_map.geojson").read_text())["features"]}
    zones = json.loads((ROOT / "data/processed/zones.geojson").read_text())["features"]
    write("zones.json", [feat(shape(f["geometry"]), zone_id=z, score=v[z].get("vulnerability_score")) for f in zones for z in [f["properties"]["zone_id"]]])
    routes = sorted(json.loads((ROOT / "data/processed/optimization/route_network.geojson").read_text())["features"], key=lambda f: -f["properties"]["road_km"])
    pick = [f for f in routes if 12 < f["properties"]["road_km"] < 40][:6]
    write("routes.json", [feat(shape(f["geometry"]).simplify(0.0002), km=f["properties"]["road_km"]) for f in pick])
    # Landing page figures: measured results of the stored Part 4 simulation, copied without change.
    import csv
    rows = [r for r in csv.DictReader((ROOT / "data/processed/optimization/scenario_results.csv").open()) if r["scenario_id"] == "severe_cold_wave"]
    res = {"scenario": "Severe cold wave simulation (-6 °C, 72 hours, synthetic demand and stock)", "source": "data/processed/optimization/scenario_results.csv",
           "methods": {r["method"]: {"coverage": float(r["coverage"]), "worst_zone": float(r["min_zone_coverage"]), "critical": int(r["critical_zone_resource_pairs"])} for r in rows}}
    (OUT / "results.json").write_text(json.dumps(res))
    print(res)
