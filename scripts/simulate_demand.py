#!/usr/bin/env python3
"""Run a HYPOTHETICAL demand-surge scenario without retraining.

Usage: python scripts/simulate_demand.py --scenario '{"temperature_delta_c": -4, "duration_days": 3}' [--issuance 2026-01-12]
       python scripts/simulate_demand.py --id cold_minus_6     (a scenario from configs/forecasting_config.yaml)
"""
import argparse
import json

import _bootstrap  # noqa: F401
from ml.forecasting import ForecastEngine
from ml.forecasting.dataset import load_fcfg
from ml.preprocessing.common import setup_logging

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenario", default=None)
    ap.add_argument("--id", default=None)
    ap.add_argument("--issuance", default=None)
    a = ap.parse_args()
    setup_logging()
    if a.id:
        sc = next((s for s in load_fcfg()["scenarios"] if s["id"] == a.id), None)
        if sc is None:
            raise SystemExit(f"unknown scenario id {a.id!r}")
    else:
        sc = json.loads(a.scenario or "{}")
    res = ForecastEngine.load().simulate_scenario(sc, issuance_date=a.issuance)
    print(json.dumps(res["summary"], indent=2))
