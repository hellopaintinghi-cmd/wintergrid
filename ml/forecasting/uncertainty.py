"""Scaled split-conformal intervals (P10 / P50 / P90).

Models are fit on the TRAIN period only. The VALIDATION period is the separate calibration set.
Scores r = (y - ŷ) / σ(ŷ) with σ(ŷ) = (ŷ + 1)^p. The exponent p ∈ {0.5, 0.75, 1} is chosen on the
validation period alone (calibrate on its first half of issuance dates, pick the p whose coverage on the
second half is closest to nominal). Simulated demand turned out multiplicative, so p = 1 is expected. Quantiles
(finite-sample corrected) are stored per resource × horizon × weather mode. Intervals are calibrated
against SIMULATED demand only; they are not validated for real humanitarian demand.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def sigma(pred, power: float = 1.0) -> np.ndarray:
    return (np.maximum(np.asarray(pred, float), 0) + 1.0) ** power


def select_power(df: pd.DataFrame, ycol: str, pcol: str, quantiles: list[float],
                 powers=(0.5, 0.75, 1.0)) -> dict:
    """Split-half selection inside the calibration period (no test data)."""
    cut = df.issuance_date.quantile(0.5)
    A, B = df[df.issuance_date <= cut], df[df.issuance_date > cut]
    nominal = quantiles[-1] - quantiles[0]
    res = {}
    for pw in powers:
        cal = calibrate(A, ycol, pcol, quantiles, pw)
        iv = intervals(B[pcol], B.horizon, cal, quantiles, power=pw)
        c = coverage(B[ycol], iv["lower"], iv["upper"])
        top = B[ycol] >= B[ycol].quantile(0.9)
        res[str(pw)] = {"coverage_second_half": c["coverage"], "mean_width": c["mean_width"],
                        "top_decile_coverage": coverage(B[ycol][top], iv["lower"][top.to_numpy()], iv["upper"][top.to_numpy()])["coverage"]}
    best = min(powers, key=lambda pw: abs(res[str(pw)]["coverage_second_half"] - nominal))
    return {"selected_power": best, "diagnostics": res}


def _q(r: np.ndarray, q: float) -> float:
    n = len(r)
    level = min(1.0, max(0.0, np.ceil((n + 1) * q) / n)) if q > 0.5 else max(0.0, np.floor((n + 1) * q) / n)
    return float(np.quantile(r, level))


def calibrate(df: pd.DataFrame, ycol: str, pcol: str, quantiles: list[float], power: float = 1.0) -> dict:
    out = {"scale_power": power}
    for h, g in df.groupby("horizon"):
        r = (g[ycol].to_numpy() - g[pcol].to_numpy()) / sigma(g[pcol], power)
        out[str(int(h))] = {str(q): _q(r, q) for q in quantiles} | {"n_calibration": int(len(r))}
    return out


def intervals(pred, horizon, cal: dict, quantiles: list[float], inflate=None, power: float | None = None) -> dict[str, np.ndarray]:
    pred, horizon = np.asarray(pred, float), np.asarray(horizon, int)
    s = sigma(pred, cal.get("scale_power", 1.0) if power is None else power)
    infl = np.ones_like(pred) if inflate is None else np.asarray(inflate, float)
    lo_q, mid_q, hi_q = (str(q) for q in quantiles)
    qlo = np.array([cal[str(h)][lo_q] for h in horizon])
    qmid = np.array([cal[str(h)][mid_q] for h in horizon])
    qhi = np.array([cal[str(h)][hi_q] for h in horizon])
    lower = np.maximum(0.0, pred + qlo * s * infl)
    median = np.maximum(0.0, pred + qmid * s)
    upper = np.maximum(0.0, pred + qhi * s * infl)
    lower = np.minimum(lower, np.minimum(pred, median))
    upper = np.maximum(upper, np.maximum(pred, median))
    return {"lower": lower, "median": median, "upper": upper}


def coverage(y, lower, upper) -> dict:
    y, lower, upper = map(lambda a: np.asarray(a, float), (y, lower, upper))
    inside = (y >= lower) & (y <= upper)
    return {"coverage": float(inside.mean()), "mean_width": float((upper - lower).mean()),
            "below_lower": float((y < lower).mean()), "above_upper": float((y > upper).mean()), "n": int(len(y))}
