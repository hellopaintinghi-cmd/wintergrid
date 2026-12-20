"""Forecast metrics: zone-level and city-aggregate, with under/over-prediction separated."""
from __future__ import annotations

import numpy as np
import pandas as pd


def metrics(y, p) -> dict:
    y, p = np.asarray(y, float), np.asarray(p, float)
    e = p - y
    sy = np.abs(y).sum()
    ss_tot = ((y - y.mean()) ** 2).sum()
    under = np.maximum(y - p, 0)
    over = np.maximum(p - y, 0)
    return {"n": int(len(y)), "mae": float(np.abs(e).mean()), "rmse": float(np.sqrt((e ** 2).mean())),
            "wape": float(np.abs(e).sum() / sy) if sy > 0 else None,
            "bias": float(e.mean()), "bias_pct": float(e.sum() / sy) if sy > 0 else None,
            "r2": float(1 - (e ** 2).sum() / ss_tot) if ss_tot > 0 else None,
            "under_mean": float(under.mean()), "under_share": float((e < 0).mean()),
            "over_mean": float(over.mean()), "over_share": float((e > 0).mean()),
            "under_wape": float(under.sum() / sy) if sy > 0 else None}


def city_metrics(df: pd.DataFrame, ycol: str, pcol: str) -> dict:
    agg = df.groupby(["issuance_date", "horizon"])[[ycol, pcol]].sum()
    return metrics(agg[ycol], agg[pcol])


def by_horizon(df: pd.DataFrame, ycol: str, pcol: str) -> dict:
    out = {"all": metrics(df[ycol], df[pcol]), "city_all": city_metrics(df, ycol, pcol)}
    for h, g in df.groupby("horizon"):
        out[f"h{int(h)}"] = metrics(g[ycol], g[pcol])
        out[f"city_h{int(h)}"] = city_metrics(g, ycol, pcol)
    return out


def improvement(model_mae: float, baseline_mae: float) -> float:
    return float(100 * (baseline_mae - model_mae) / baseline_mae) if baseline_mae > 0 else float("nan")
