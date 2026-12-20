#!/usr/bin/env python3
"""Run the full WinterGrid Part 1 data pipeline:
weather → zones (OSM) → synthetic data → cleaning → features → master → 70/15/15 splits → manifest.

Usage:
    python scripts/run_data_pipeline.py [--config ...] [--refresh]
"""
import argparse

import _bootstrap  # noqa: F401
from ml.preprocessing.common import load_config, setup_logging
from ml.preprocessing.pipeline import run


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=None)
    ap.add_argument("--refresh", action="store_true", help="re-download weather and OSM data")
    args = ap.parse_args()
    setup_logging()
    result = run(load_config(args.config), refresh=args.refresh)
    m, info = result["master"], result["info"]
    print(f"\nmaster: {m.shape[0]} rows × {m.shape[1]} cols")
    for k, (a, b, n) in info["split_date_ranges"].items():
        print(f"  {k:10s} {a} → {b}  ({n} dates, {int((m.split == k).sum())} rows)")


if __name__ == "__main__":
    main()
