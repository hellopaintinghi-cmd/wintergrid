"""Shared helpers: configuration, paths, logging, HTTP with retries + caching, geo maths."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from pathlib import Path
from typing import Any

import numpy as np
import requests
import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = PROJECT_ROOT / "configs" / "data_config.yaml"

logger = logging.getLogger("wintergrid")


def setup_logging(level: int = logging.INFO) -> None:
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
                        datefmt="%H:%M:%S")


def load_config(path: str | os.PathLike | None = None) -> dict[str, Any]:
    path = Path(path or os.environ.get("WINTERGRID_CONFIG", DEFAULT_CONFIG))
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    with open(path, encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)
    cfg["_config_path"] = str(path)
    return cfg


def data_path(cfg: dict, key: str, *parts: str) -> Path:
    """Resolve ``cfg['paths'][key] / parts`` under the project root and create the folder."""
    p = PROJECT_ROOT / cfg["paths"][key]
    p.mkdir(parents=True, exist_ok=True)
    return p.joinpath(*parts)


# --------------------------------------------------------------------------- HTTP
class FetchError(RuntimeError):
    pass


def _cache_file(cache_dir: Path, key: str) -> Path:
    return cache_dir / f"{hashlib.sha256(key.encode()).hexdigest()[:20]}.json"


def fetch_json(url: str, *, params: dict | None = None, data: dict | None = None,
               cache_dir: Path | None = None, max_retries: int = 4, backoff_base_s: float = 5,
               timeout_s: float = 120, user_agent: str = "WinterGrid/0.1",
               refresh: bool = False) -> Any:
    """GET (or POST if ``data``) a JSON endpoint with exponential backoff and a disk cache."""
    key = json.dumps({"url": url, "params": params, "data": data}, sort_keys=True)
    cache_path = _cache_file(cache_dir, key) if cache_dir else None
    if cache_path and cache_path.exists() and not refresh:
        logger.info("cache hit %s", cache_path.name)
        return json.loads(cache_path.read_text())

    headers = {"User-Agent": user_agent}
    last_err: Exception | None = None
    for attempt in range(max_retries):
        try:
            if data is not None:
                r = requests.post(url, data=data, headers=headers, timeout=timeout_s)
            else:
                r = requests.get(url, params=params, headers=headers, timeout=timeout_s)
            if r.status_code in (429, 500, 502, 503, 504):
                raise FetchError(f"HTTP {r.status_code}")
            r.raise_for_status()
            payload = r.json()
            if isinstance(payload, dict) and payload.get("error") is True:
                raise FetchError(f"API error: {payload.get('reason')}")
            if cache_path:
                cache_path.parent.mkdir(parents=True, exist_ok=True)
                cache_path.write_text(json.dumps(payload))
            return payload
        except (requests.RequestException, ValueError, FetchError) as err:
            last_err = err
            wait = backoff_base_s * (2 ** attempt)
            logger.warning("request to %s failed (%s); attempt %d/%d", url, err, attempt + 1, max_retries)
            if attempt < max_retries - 1:
                time.sleep(wait)
    raise FetchError(f"giving up on {url}: {last_err}")


# --------------------------------------------------------------------------- geo
EARTH_RADIUS_KM = 6371.0088


def haversine_km(lat1, lon1, lat2, lon2):
    """Vectorised great-circle distance in km (numpy broadcasting)."""
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    dlat, dlon = lat2 - lat1, lon2 - lon1
    a = np.sin(dlat / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin(dlon / 2) ** 2
    return 2 * EARTH_RADIUS_KM * np.arcsin(np.sqrt(a))


def distance_matrix_km(lat_a, lon_a, lat_b, lon_b) -> np.ndarray:
    lat_a, lon_a = np.asarray(lat_a)[:, None], np.asarray(lon_a)[:, None]
    lat_b, lon_b = np.asarray(lat_b)[None, :], np.asarray(lon_b)[None, :]
    return haversine_km(lat_a, lon_a, lat_b, lon_b)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
