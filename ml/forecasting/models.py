"""Model factory and serialisation. All candidate models are GLOBAL (one per resource, all zones and
horizons; horizon is a feature), i.e. direct multi-horizon forecasting."""
from __future__ import annotations

import json
from pathlib import Path

import joblib
import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler


def monotone_map(columns: list[str]) -> dict[str, int]:
    """Domain constraints: demand must not DECREASE when it gets colder or cold spells lengthen.
    -1 = non-increasing in the feature (temperatures, anomalies), +1 = non-decreasing (cold-day counts)."""
    out = {}
    for c in columns:
        if c.startswith(("obs_", "fc_")) and ("temp" in c or "tmin" in c):
            out[c] = -1
        elif c in ("obs_consecutive_cold_days", "obs_cold_days_last_7d"):
            out[c] = 1
        else:
            out[c] = 0
    return out


def _monotone_on_fit(est, name: str):
    """Set constraints from the training frame's column names at fit time (keeps make_model signature simple)."""
    orig = est.fit

    def fit(X, y, **kw):
        del est.fit                                    # restore the class method (keeps the model picklable)
        cst = monotone_map(list(X.columns))
        if name == "hist_gradient_boosting":
            est.set_params(monotonic_cst=cst)
        else:
            est.set_params(monotone_constraints=cst)
        return orig(X, y, **kw)

    est.fit = fit
    return est


MONOTONE = True


def make_model(name: str, params: dict, seed: int, monotone: bool | None = None):
    mono = MONOTONE if monotone is None else monotone
    est = _make(name, params, seed)
    return _monotone_on_fit(est, name) if mono and name in ("hist_gradient_boosting", "xgboost") else est


def _make(name: str, params: dict, seed: int):
    p = dict(params)
    if name == "ridge":
        return make_pipeline(SimpleImputer(strategy="median"), StandardScaler(), Ridge(**p))
    if name == "random_forest":
        return make_pipeline(SimpleImputer(strategy="median"),
                             RandomForestRegressor(n_estimators=150, random_state=seed, n_jobs=-1, **p))
    if name == "hist_gradient_boosting":
        return HistGradientBoostingRegressor(random_state=seed, **p)
    if name == "xgboost":
        from xgboost import XGBRegressor
        return XGBRegressor(random_state=seed, n_jobs=4, tree_method="hist", **p)
    raise ValueError(f"unknown model {name!r}")


def predict(model, X) -> np.ndarray:
    return np.maximum(np.asarray(model.predict(X), dtype=float), 0.0)   # demand is non-negative


def save_model(model, name: str, path_stem: Path) -> str:
    """XGBoost → portable JSON; scikit-learn → joblib. Returns the written file name."""
    if name == "xgboost":
        f = path_stem.with_suffix(".xgb.json")
        model.save_model(f)
        meta = {"params": model.get_params()}
        path_stem.with_suffix(".xgb.meta.json").write_text(json.dumps(meta, default=str))
        return f.name
    f = path_stem.with_suffix(".joblib")
    joblib.dump(model, f, compress=3)
    return f.name


def load_model(name: str, file: Path):
    if name == "xgboost":
        from xgboost import XGBRegressor
        m = XGBRegressor()
        m.load_model(file)
        return m
    return joblib.load(file)
