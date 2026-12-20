"""OpenStreetMap roads/places via Overpass and the 30-zone demonstration grid."""
from __future__ import annotations

import json

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import LineString, Point, box

from .common import FetchError, data_path, fetch_json, haversine_km, logger


def _overpass_queries(cfg: dict) -> list[str]:
    """Small queries (named places + roads in horizontal strips) so each one is cheap for Overpass."""
    b, t = cfg["city"]["bbox"], cfg["osm"]["timeout_s"]
    roads = "|".join(cfg["osm"]["road_classes"])
    places = "|".join(cfg["osm"]["place_types"])
    bb = f'{b["south"]},{b["west"]},{b["north"]},{b["east"]}'
    qs = [f'[out:json][timeout:{t}];node["place"~"^({places})$"]["name"]({bb});out;']
    strips = np.linspace(b["south"], b["north"], cfg["osm"].get("road_strips", 4) + 1)
    for s, n in zip(strips[:-1], strips[1:]):
        qs.append(f'[out:json][timeout:{t}];way["highway"~"^({roads})$"]'
                  f'({s:.4f},{b["west"]},{n:.4f},{b["east"]});out tags geom;')
    return qs


def fetch_osm(cfg: dict, refresh: bool = False) -> dict | None:
    """Fetch roads + named places. Returns None (and logs) if any query fails on every endpoint."""
    raw_path = data_path(cfg, "raw", "osm_prayagraj_overpass.json")
    if raw_path.exists() and not refresh:
        logger.info("using cached OSM extract %s", raw_path)
        return json.loads(raw_path.read_text())
    http, cache_dir = cfg["http"], data_path(cfg, "cache", "overpass")
    merged, endpoints, stamp = {}, [], None
    for i, query in enumerate(_overpass_queries(cfg)):
        payload = None
        for ep in cfg["osm"]["endpoints"]:
            try:
                logger.info("Overpass query %d → %s", i, ep)
                payload = fetch_json(ep, data={"data": query}, cache_dir=cache_dir,
                                     max_retries=http["max_retries"], backoff_base_s=http["backoff_base_s"],
                                     timeout_s=cfg["osm"]["timeout_s"] + 30, user_agent=http["user_agent"],
                                     refresh=refresh)
                if "elements" not in payload:
                    raise FetchError("malformed Overpass response")
                endpoints.append(ep)
                stamp = (payload.get("osm3s") or {}).get("timestamp_osm_base", stamp)
                break
            except FetchError as err:
                logger.warning("Overpass endpoint %s failed: %s", ep, err)
                payload = None
        if payload is None:
            logger.error("Overpass unavailable; continuing without OSM roads/places "
                         "(re-run later: completed queries are cached).")
            return None
        for el in payload["elements"]:
            merged[(el["type"], el["id"])] = el
    out = {"osm3s": {"timestamp_osm_base": stamp}, "_endpoint": sorted(set(endpoints)),
           "elements": list(merged.values())}
    raw_path.write_text(json.dumps(out))
    return out


def osm_to_frames(payload: dict | None):
    """Split Overpass JSON into a roads GeoDataFrame and a places GeoDataFrame (EPSG:4326)."""
    roads, places = [], []
    for el in (payload or {}).get("elements", []):
        tags = el.get("tags", {})
        if el["type"] == "way" and "geometry" in el and len(el["geometry"]) >= 2:
            roads.append({"osm_id": el["id"], "highway": tags.get("highway"),
                          "name": tags.get("name"),
                          "geometry": LineString([(p["lon"], p["lat"]) for p in el["geometry"]])})
        elif el["type"] == "node":
            places.append({"osm_id": el["id"], "place": tags.get("place"),
                           "name": tags.get("name:en") or tags.get("name"),
                           "geometry": Point(el["lon"], el["lat"])})
    roads_gdf = gpd.GeoDataFrame(roads, geometry="geometry", crs="EPSG:4326") if roads else \
        gpd.GeoDataFrame(columns=["osm_id", "highway", "name", "geometry"], geometry="geometry", crs="EPSG:4326")
    places_gdf = gpd.GeoDataFrame(places, geometry="geometry", crs="EPSG:4326") if places else \
        gpd.GeoDataFrame(columns=["osm_id", "place", "name", "geometry"], geometry="geometry", crs="EPSG:4326")
    return roads_gdf.drop_duplicates("osm_id"), places_gdf.drop_duplicates("osm_id")


def build_zones(cfg: dict, roads: gpd.GeoDataFrame, places: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Create rows×cols rectangular demonstration zones over the bbox and attach OSM metrics."""
    b, z = cfg["city"]["bbox"], cfg["zones"]
    rows, cols = z["grid_rows"], z["grid_cols"]
    lats = np.linspace(b["south"], b["north"], rows + 1)
    lons = np.linspace(b["west"], b["east"], cols + 1)
    recs, n = [], 0
    for r in range(rows):              # r = 0 is the northern-most row
        for c in range(cols):
            n += 1
            s, nth = lats[rows - r - 1], lats[rows - r]
            recs.append({"zone_id": f"Z{n:02d}", "grid_row": r + 1, "grid_col": c + 1,
                         "geometry": box(lons[c], s, lons[c + 1], nth)})
    zones = gpd.GeoDataFrame(recs, geometry="geometry", crs="EPSG:4326")
    proj = zones.to_crs(z["projected_crs"])
    zones["area_km2"] = (proj.area / 1e6).round(3)
    cent = proj.centroid.to_crs("EPSG:4326")
    zones["centroid_lat"], zones["centroid_lon"] = cent.y.round(6), cent.x.round(6)

    # Road length per zone (real OSM-derived metric).
    if len(roads):
        r_proj = roads.to_crs(z["projected_crs"])
        inter = gpd.overlay(r_proj[["highway", "geometry"]], proj[["zone_id", "geometry"]],
                            how="intersection", keep_geom_type=True)
        inter["len_km"] = inter.length / 1000
        major = inter["highway"].str.replace("_link", "").isin(
            ["motorway", "trunk", "primary", "secondary", "tertiary"])
        tot = inter.groupby("zone_id")["len_km"].sum()
        maj = inter[major].groupby("zone_id")["len_km"].sum()
        zones["road_length_km"] = zones["zone_id"].map(tot).fillna(0).round(3)
        zones["major_road_length_km"] = zones["zone_id"].map(maj).fillna(0).round(3)
        zones["road_density_km_per_km2"] = (zones["road_length_km"] / zones["area_km2"]).round(3)
        zones["road_data_source"] = "openstreetmap"
    else:
        zones["road_length_km"] = np.nan
        zones["major_road_length_km"] = np.nan
        zones["road_density_km_per_km2"] = np.nan
        zones["road_data_source"] = "unavailable"

    # Label each zone with the nearest named OSM locality (a hint, not an official boundary).
    labels = []
    for _, zr in zones.iterrows():
        nearest = None
        if len(places):
            inside = places[places.within(zr.geometry)]
            cand = inside if len(inside) else places
            d = haversine_km(zr.centroid_lat, zr.centroid_lon, cand.geometry.y.values, cand.geometry.x.values)
            i = int(np.argmin(d))
            if d[i] < 3.0:
                nearest = cand.iloc[i]["name"]
        labels.append(nearest)
    zones["nearest_osm_locality"] = labels
    zones["zone_name"] = [f"{zid} – near {lab} (demo grid)" if lab else f"{zid} – grid R{r}C{c} (demo grid)"
                          for zid, lab, r, c in zip(zones.zone_id, labels, zones.grid_row, zones.grid_col)]
    zones["boundary_type"] = "synthetic_demo_grid"
    zones["data_type"] = "derived"
    cols_order = ["zone_id", "zone_name", "grid_row", "grid_col", "area_km2", "centroid_lat",
                  "centroid_lon", "road_length_km", "major_road_length_km", "road_density_km_per_km2",
                  "nearest_osm_locality", "road_data_source", "boundary_type", "data_type", "geometry"]
    return zones[cols_order]


def save_geo(cfg: dict, refresh: bool = False):
    payload = fetch_osm(cfg, refresh=refresh)
    roads, places = osm_to_frames(payload)
    zones = build_zones(cfg, roads, places)
    out = data_path(cfg, "processed", "zones.geojson")
    if out.exists():
        out.unlink()
    zones.to_file(out, driver="GeoJSON")
    if len(roads):
        rp = data_path(cfg, "processed", "road_network.geojson")
        if rp.exists():
            rp.unlink()
        roads.assign(data_type="real", source="openstreetmap").to_file(rp, driver="GeoJSON")
    logger.info("zones: %d, roads: %d, places: %d", len(zones), len(roads), len(places))
    meta = {"osm_endpoint": (payload or {}).get("_endpoint"),
            "osm_timestamp": ((payload or {}).get("osm3s") or {}).get("timestamp_osm_base"),
            "n_roads": int(len(roads)), "n_places": int(len(places))}
    return zones, meta
