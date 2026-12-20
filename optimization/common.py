"""Shared helpers: configuration, hashing, clock parsing."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import yaml

from ml.preprocessing.common import PROJECT_ROOT

RESOURCES = ["blankets", "food_packages", "warm_clothing"]


def load_ocfg(path: str | Path | None = None) -> dict:
    p = Path(path) if path else PROJECT_ROOT / "configs" / "optimization_config.yaml"
    return yaml.safe_load(p.read_text())


def stable_hash(obj, n: int = 10) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()[:n]


def hhmm(s: str) -> int:
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def window(s: str) -> tuple[int, int]:
    a, b = s.split("-")
    return hhmm(a), hhmm(b)


def clock(minute: float) -> str:
    """Plan minute (0 = 00:00 of plan day 1) -> 'D1 18:05'."""
    m = int(round(minute))
    return f"D{m // 1440 + 1} {m % 1440 // 60:02d}:{m % 60:02d}"
