#!/usr/bin/env python3
"""Download historical daily weather for Prayagraj from Open-Meteo → data/raw/weather_history.csv.

Usage:
    python scripts/fetch_weather.py [--config configs/data_config.yaml] [--refresh]
"""
import argparse

import _bootstrap  # noqa: F401
from ml.preprocessing.common import load_config, setup_logging
from ml.preprocessing.weather import clean_weather, save_weather


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=None, help="YAML config (default configs/data_config.yaml)")
    ap.add_argument("--refresh", action="store_true", help="ignore the API cache and re-download")
    args = ap.parse_args()
    setup_logging()
    cfg = load_config(args.config)
    out, df = save_weather(cfg, refresh=args.refresh)
    _, report = clean_weather(df)
    print(f"{out}: {len(df)} days, {df['date'].min()} → {df['date'].max()}; quality: {report}")


if __name__ == "__main__":
    main()
