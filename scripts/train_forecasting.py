#!/usr/bin/env python3
"""Train Part 3 demand forecasters: baselines, model search, rolling-origin backtests, conformal calibration,
ablations, robustness tests and final test evaluation. Writes ml/models/forecasting/* and the metric files in
data/processed/forecasting/.

Usage: python scripts/train_forecasting.py
"""
import json

import _bootstrap  # noqa: F401
from ml.forecasting.pipeline import train_and_evaluate
from ml.preprocessing.common import setup_logging

if __name__ == "__main__":
    setup_logging()
    T = train_and_evaluate()
    r = T["report"]
    print(json.dumps({res: {"model": r["selection"][res]["selected"], "test_mae": round(r["test"][res]["all"]["mae"], 3),
                            "improvement_vs_naive_pct": round(r["test"][res]["all"]["improvement_vs_naive_pct"], 1),
                            "coverage_p10_p90": round(r["test"][res]["coverage"]["all"]["coverage"], 3)}
                      for res in r["test"]}, indent=2))
    print("training seconds:", r["training_seconds"])
