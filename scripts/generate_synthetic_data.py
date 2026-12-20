#!/usr/bin/env python3
"""Generate the seeded synthetic datasets (demographics, donation centres, shelters, volunteers,
zone-wise daily demand). Requires data/raw/weather_history.csv (fetched automatically if missing).

Usage:
    python scripts/generate_synthetic_data.py [--config ...] [--seed 42]
"""
import argparse

import _bootstrap  # noqa: F401
from ml.preprocessing.common import load_config, setup_logging
from ml.preprocessing.pipeline import (generate_synthetic, load_or_build_zones, load_or_fetch_weather,
                                       write_synthetic)
from ml.preprocessing.weather import clean_weather


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=None)
    ap.add_argument("--seed", type=int, default=None, help="override project.random_seed")
    args = ap.parse_args()
    setup_logging()
    cfg = load_config(args.config)
    if args.seed is not None:
        cfg["project"]["random_seed"] = args.seed
    weather, _ = clean_weather(load_or_fetch_weather(cfg))
    zones, _ = load_or_build_zones(cfg)
    data = generate_synthetic(cfg, zones, weather)
    write_synthetic(cfg, data)
    for k, v in data.items():
        if not k.startswith("_"):
            print(f"{k:20s} {v.shape}")


if __name__ == "__main__":
    main()
