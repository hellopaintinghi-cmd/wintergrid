"""Forecast attributions. XGBoost: exact TreeSHAP via ``pred_contribs`` (no extra dependency).
Other model families: group occlusion (replace a group with training medians). Attributions are
model associations, not causal effects."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .features import feature_groups

GROUP_LABEL = {"history": "recent demand history & calendar", "weather": "observed & forecast weather",
               "demographics": "zone demographics & neighbouring demand", "vulnerability": "WVI vulnerability dimensions"}


def feature_group_of(r: str) -> dict[str, str]:
    m = {}
    for g, cols in feature_groups(r).items():
        for c in cols:
            m.setdefault(c, g)
    return m


def shap_values(model, family: str, X: pd.DataFrame, medians: dict | None = None, r: str | None = None):
    """Returns (per-feature contributions DataFrame, base value array). Contributions are in model output units."""
    if family == "xgboost":
        import xgboost as xgb
        booster = model.get_booster()
        contrib = booster.predict(xgb.DMatrix(X, missing=np.nan), pred_contribs=True)
        obj = model.get_params().get("objective", "")
        phi = pd.DataFrame(contrib[:, :-1], columns=X.columns, index=X.index)
        base = contrib[:, -1]
        if "poisson" in str(obj):
            # Poisson models explain log-demand; report contributions in log space (documented).
            phi.attrs["space"] = "log_demand"
        else:
            phi.attrs["space"] = "demand"
        return phi, base
    # Occlusion fallback by group
    from .models import predict
    base_pred = predict(model, X)
    groups = feature_group_of(r)
    phi = pd.DataFrame(0.0, index=X.index, columns=X.columns)
    for g in set(groups.values()):
        cols = [c for c in X.columns if groups.get(c) == g]
        Xo = X.copy()
        for c in cols:
            Xo[c] = (medians or {}).get(c, np.nan)
        delta = base_pred - predict(model, Xo)
        for c in cols:
            phi[c] = delta / len(cols)
    phi.attrs["space"] = "demand_occlusion"
    return phi, np.zeros(len(X))


def group_contributions(phi: pd.DataFrame, r: str) -> pd.DataFrame:
    groups = feature_group_of(r)
    return phi.T.groupby(lambda c: groups.get(c, "other")).sum().T


def global_importance(phi: pd.DataFrame) -> pd.Series:
    return phi.abs().mean().sort_values(ascending=False)


def explain_row(phi_row: pd.Series, x_row: pd.Series, r: str, space: str, k: int = 5) -> dict:
    groups = feature_group_of(r)
    g = phi_row.groupby(lambda c: groups.get(c, "other")).sum()
    top = phi_row.reindex(phi_row.abs().sort_values(ascending=False).index[:k])
    return {"attribution_space": space,
            "group_contributions": {k2: round(float(v), 4) for k2, v in g.sort_values(key=abs, ascending=False).items()},
            "top_features": [{"feature": f, "group": groups.get(f, "other"), "value": _py(x_row.get(f)),
                              "contribution": round(float(v), 4)} for f, v in top.items()]}


def _py(v):
    try:
        f = float(v)
        return None if np.isnan(f) else round(f, 3)
    except (TypeError, ValueError):
        return v
