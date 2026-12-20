"""Mandatory naive baselines (Ridge lives in models.py as a learned baseline)."""
from __future__ import annotations

import numpy as np
import pandas as pd

NAIVE = ["persistence", "seasonal_naive", "rolling_mean_7"]


def naive_predict(df: pd.DataFrame, resource: str, method: str) -> np.ndarray:
    col = {"persistence": f"{resource}__lag1",               # last observed day (t0)
           "seasonal_naive": f"{resource}__seasonal_naive",  # same weekday one week before the target
           "rolling_mean_7": f"{resource}__roll7_mean"}[method]
    return np.maximum(df[col].to_numpy(dtype=float), 0.0)
