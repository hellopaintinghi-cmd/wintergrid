#!/usr/bin/env python3
"""Print the Part 3 evaluation summary from data/processed/forecasting/evaluation_metrics.json and verify that
the saved artifacts reload and reproduce the stored test predictions.

Usage: python scripts/evaluate_forecasting.py
"""
import json

import numpy as np
import pandas as pd

import _bootstrap  # noqa: F401
from ml.forecasting import ForecastEngine
from ml.forecasting.dataset import RESOURCES, load_fcfg
from ml.forecasting.features import build_samples
from ml.forecasting.models import predict
from ml.preprocessing.common import PROJECT_ROOT, setup_logging

if __name__ == "__main__":
    setup_logging()
    fcfg = load_fcfg()
    od = PROJECT_ROOT / fcfg["paths"]["outputs"]
    m = json.loads((od / "evaluation_metrics.json").read_text())
    rows = []
    for r in RESOURCES:
        for h in ("h1", "h2", "h3"):
            x = m["test"][r][h]
            rows.append({"resource": r, "horizon_h": int(h[1]) * 24, "MAE": x["mae"], "RMSE": x["rmse"], "WAPE": x["wape"],
                         "bias": x["bias"], "R2": x["r2"], "impr_vs_naive_%": x["improvement_vs_naive_pct"],
                         "cov_P10_P90": m["test"][r]["coverage"][h]["coverage"]})
    print(pd.DataFrame(rows).round(3).to_string(index=False))
    # Reload check: saved artifacts reproduce stored test predictions.
    eng = ForecastEngine.load()
    iv = pd.read_csv(od / "forecast_intervals.csv", parse_dates=["issuance_date"])
    S = build_samples(eng.inputs, eng.static, eng.inputs.issuance_positions(["test"]), [1, 2, 3],
                      "simulated_forecast", eng.noise)
    worst = 0.0
    for r in RESOURCES:
        fam, model, feats = eng.models[r]
        x = S[S[f"target_{r}"].notna()].copy()
        x["p"] = predict(model, x[feats])
        j = iv[iv.resource == r].merge(x[["zone_id", "issuance_date", "horizon", "p"]],
                                       on=["zone_id", "issuance_date", "horizon"])
        worst = max(worst, float(np.abs(j.point - j.p).max()))
    print(f"artifact reload check: max |stored - recomputed| = {worst:.4f} ->", "OK" if worst < 0.01 else "MISMATCH")
