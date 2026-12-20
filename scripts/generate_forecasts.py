#!/usr/bin/env python3
"""Generate 24/48/72 h forecasts, shortage projections, demo scenarios and GeoJSON from saved artifacts.

Usage: python scripts/generate_forecasts.py [--live]   (--live: real Open-Meteo forecast, offline fallback)
"""
import argparse
import json

import _bootstrap  # noqa: F401
from ml.preprocessing.common import setup_logging

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--live", action="store_true")
    a = ap.parse_args()
    setup_logging()
    if a.live:
        from ml.forecasting import ForecastEngine
        res = ForecastEngine.load().forecast_live()
        print(json.dumps({"meta": {k: v for k, v in res["meta"].items() if k != "weather"},
                          "weather_source": res["meta"]["weather"]["source"],
                          "first_records": res["forecasts"][:4]}, indent=2, default=str))
    else:
        from ml.forecasting.pipeline import generate_outputs
        out = generate_outputs()
        print(json.dumps({"latency_ms": out["latency_ms"],
                          "scenarios": {k: v["explanation"] for k, v in out["scenarios"].items()}}, indent=2))
