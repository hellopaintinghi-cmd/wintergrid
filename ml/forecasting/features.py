"""Forecast feature construction. Every value is looked up by CALENDAR DATE relative to issuance t0.

Demand lags are defined relative to issuance: lag1 = demand on t0, lag2 = t0-1, lag3 = t0-2,
lag7 = t0-6, lag14 = t0-13. A lag whose date belongs to a different winter season is set to NaN
(never bridged). The seasonal-naive value is demand on target_date - 7 (always <= t0 for h <= 3).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ml.preprocessing.features import weather_features
from ml.vulnerability.features import ContextBuilder, Part1Data, derive_features, load_vcfg
from ml.vulnerability.inference import VulnerabilityEngine

from .dataset import RESOURCES, ForecastInputs

LAGS = [1, 2, 3, 7, 14]
OBS_MAP = {  # Part 1 weather feature (describes <= t-1) -> issuance feature (describes <= t0)
    "temp_min_c_lag1": "obs_temp_min_c", "temp_max_c_lag1": "obs_temp_max_c", "temp_mean_c_lag1": "obs_temp_mean_c",
    "apparent_temp_min_c_lag1": "obs_apparent_temp_min_c", "apparent_temp_mean_c_lag1": "obs_apparent_temp_mean_c",
    "humidity_mean_pct_lag1": "obs_humidity_mean_pct", "wind_speed_max_kmh_lag1": "obs_wind_speed_max_kmh",
    "precipitation_mm_lag1": "obs_precipitation_mm", "cloud_cover_mean_pct_lag1": "obs_cloud_cover_mean_pct",
    "temp_anomaly_c_lag1": "obs_temp_anomaly_c", "tmin_anomaly_c_lag1": "obs_tmin_anomaly_c",
    "consecutive_cold_days_lag1": "obs_consecutive_cold_days", "temp_mean_roll3_c": "obs_temp_mean_roll3_c",
    "temp_mean_roll7_c": "obs_temp_mean_roll7_c", "temp_min_roll3_c": "obs_temp_min_roll3_c",
    "temp_min_roll7_c": "obs_temp_min_roll7_c", "apparent_temp_mean_roll7_c": "obs_apparent_temp_mean_roll7_c",
    "precipitation_sum_7d_mm": "obs_precipitation_7d_mm", "cold_days_last_7d": "obs_cold_days_last_7d",
}
FC_VARS = {"temp_min_c": "fc_temp_min_c", "temp_max_c": "fc_temp_max_c",
           "apparent_temp_mean_c": "fc_apparent_temp_mean_c", "wind_speed_max_kmh": "fc_wind_speed_max_kmh",
           "humidity_mean_pct": "fc_humidity_mean_pct", "precipitation_mm": "fc_precipitation_mm"}
STATIC_COLS = ["population", "population_density_per_km2", "elderly_ratio", "homeless_ratio",
               "low_income_household_ratio", "outdoor_worker_ratio", "priority_population",
               "centroid_lat", "centroid_lon", "road_density_km_per_km2", "shelter_accessibility_score",
               "dist_nearest_shelter_km"]
WVI_COLS = ["wvi_environmental", "wvi_social", "wvi_infrastructure", "wvi_core"]
CAL_COLS = ["horizon", "target_dow", "target_is_weekend", "target_month", "target_day_of_season",
            "dos_sin", "dos_cos", "dow_sin", "dow_cos"]


def demand_feature_names(r: str) -> list[str]:
    return ([f"{r}__lag{k}" for k in LAGS] +
            [f"{r}__{n}" for n in ("roll7_mean", "roll7_std", "roll14_mean", "growth_3v7", "trend7",
                                   "season_mean_to_date", "seasonal_naive", "nb_lag1", "nb_roll7_mean")])


def feature_groups(r: str) -> dict[str, list[str]]:
    d = demand_feature_names(r)
    return {
        "history": [c for c in d if "__nb_" not in c] + CAL_COLS,
        "weather": list(OBS_MAP.values()) + list(FC_VARS.values()) + ["fc_tmin_change_c"],
        "demographics": STATIC_COLS + [f"{r}__nb_lag1", f"{r}__nb_roll7_mean"],
        "vulnerability": WVI_COLS,
    }


def model_features(r: str, groups: list[str] | None = None) -> list[str]:
    g = feature_groups(r)
    out = []
    for name in groups or list(g):
        out += [c for c in g[name] if c not in out]
    return out


# ----------------------------------------------------------------------------- static & vulnerability
class StaticContext:
    """Zone static attributes and Part 2 vulnerability dimensions, consistent with the WVI engine."""

    def __init__(self, inputs: ForecastInputs, part1: Part1Data | None = None):
        self.inputs = inputs
        self.vcfg = load_vcfg()
        self.part1 = part1 or Part1Data.load()
        self.builder = ContextBuilder(self.part1, self.vcfg)
        self.vengine = VulnerabilityEngine.load(data=self.part1)
        z = inputs.zones.set_index("zone_id").loc[inputs.zone_ids]
        A = np.zeros((len(z), len(z)))
        geoms = list(z.geometry)
        for i in range(len(z)):
            for j in range(len(z)):
                if i != j and geoms[i].intersects(geoms[j]):
                    A[i, j] = 1
        self.adjacency = A / A.sum(1, keepdims=True)

    def static_frame(self, factors: dict | None = None) -> pd.DataFrame:
        ctx = self.builder.build(factors)
        d = self.inputs.demographics.set_index("zone_id")
        z = self.inputs.zones.set_index("zone_id")
        out = ctx[["zone_id", "population", "population_density_per_km2", "elderly_ratio", "homeless_ratio",
                   "low_income_household_ratio", "outdoor_worker_ratio", "priority_population",
                   "road_density_km_per_km2", "dist_nearest_shelter_km"]].copy()
        out["centroid_lat"] = z.loc[out.zone_id, "centroid_lat"].values
        out["centroid_lon"] = z.loc[out.zone_id, "centroid_lon"].values
        out["shelter_accessibility_score"] = d.loc[out.zone_id, "shelter_accessibility_score"].values
        return out.set_index("zone_id").loc[self.inputs.zone_ids].reset_index()

    def wvi(self, wf_rows: pd.DataFrame, factors: dict | None = None) -> pd.DataFrame:
        """WVI dimensions for each (zone, issuance). Resource scarcity is EXCLUDED to avoid circularity:
        it depends on demand history and on current supply snapshots."""
        from ml.vulnerability.features import DEMAND_HISTORY_COLS, WEATHER_COLS
        frame = wf_rows[["zone_id", "issuance_date"] + WEATHER_COLS].copy()
        for c in DEMAND_HISTORY_COLS:
            frame[c] = np.nan
        frame = derive_features(frame.merge(self.builder.build(factors), on="zone_id"), self.vcfg)
        s = self.vengine.scorer.score(frame, return_contributions=False)
        w = self.vengine.scorer.dimension_weights
        core = sum(w[d] * s[d] for d in ("environmental_exposure", "social_susceptibility",
                                         "infrastructure_accessibility")) / (1 - w["resource_scarcity"])
        return pd.DataFrame({"zone_id": frame.zone_id.values, "issuance_date": frame.issuance_date.values,
                             "wvi_environmental": s.environmental_exposure.values,
                             "wvi_social": s.social_susceptibility.values,
                             "wvi_infrastructure": s.infrastructure_accessibility.values, "wvi_core": core.values,
                             "wvi_score": s.vulnerability_score.values})   # display only, NOT a model feature


# ----------------------------------------------------------------------------- weather
def observed_weather_features(cfg: dict, weather: pd.DataFrame, train_end: pd.Timestamp) -> pd.DataFrame:
    """Per issuance date t0: features describing observed weather up to and including t0."""
    wf = weather_features(cfg, weather, train_end)            # row t describes <= t-1
    wf["issuance_date"] = wf["date"] - pd.Timedelta(days=1)  # so row t0 describes <= t0
    keep = ["issuance_date"] + list(OBS_MAP)
    return wf[keep]


def forecast_noise(inputs: ForecastInputs, seed: int) -> dict[str, np.ndarray]:
    """Deterministic standard-normal draws per (calendar position, lead day, variable)."""
    rng = np.random.default_rng(seed + 1000)
    return {v: rng.standard_normal((len(inputs.dates) + 10, 3)) for v in FC_VARS}


def target_weather(inputs: ForecastInputs, weather: pd.DataFrame, i0: np.ndarray, h: int, mode: str,
                   noise: dict[str, np.ndarray], provided: pd.DataFrame | None = None) -> pd.DataFrame:
    """Weather for target date t0+h as available at issuance, by mode (see config)."""
    w = weather.set_index("date")
    dates0 = inputs.dates[i0] if len(i0) and i0.max() < len(inputs.dates) else pd.DatetimeIndex(
        [inputs.dates[0] + pd.Timedelta(days=int(p)) for p in i0])
    tdates = dates0 + pd.Timedelta(days=h)
    out = pd.DataFrame({"issuance_date": dates0})
    sd = inputs.fcfg["forecast_error_sd"]
    for v, name in FC_VARS.items():
        obs0 = w[v].reindex(dates0).to_numpy()
        truth = w[v].reindex(tdates).to_numpy()
        if mode == "oracle":
            val = truth
        elif mode == "persistence":
            val = obs0
        elif mode == "simulated_forecast":
            val = truth + sd[v][h - 1] * noise[v][np.clip(i0, 0, len(noise[v]) - 1), h - 1]
        elif mode == "provided":
            if provided is None:
                raise ValueError("weather mode 'provided' needs a forecast table")
            val = provided.set_index("date")[v].reindex(tdates).to_numpy()
            val = np.where(np.isnan(val), obs0, val)           # missing forecast value -> persistence
        else:
            raise ValueError(f"unknown weather mode {mode!r}")
        if v in ("humidity_mean_pct",):
            val = np.clip(val, 0, 100)
        if v in ("precipitation_mm", "wind_speed_max_kmh"):
            val = np.maximum(val, 0)
        out[name] = val
    out["fc_tmin_change_c"] = out["fc_temp_min_c"] - w["temp_min_c"].reindex(dates0).to_numpy()
    return out


# ----------------------------------------------------------------------------- demand history
def _gather(arr: np.ndarray, pos: np.ndarray) -> np.ndarray:
    pos_c = np.clip(pos, 0, arr.shape[1] - 1)
    out = arr[:, pos_c]
    out[:, (pos < 0) | (pos >= arr.shape[1])] = np.nan
    return out


def demand_features(inputs: ForecastInputs, panel: dict[str, np.ndarray], i0: np.ndarray, h: int,
                    adjacency: np.ndarray) -> dict[str, np.ndarray]:
    """Arrays of shape (n_zones, n_issuance) per feature. Lags crossing a season boundary -> NaN."""
    season = np.append(inputs.season, [""] * 10)
    s0 = season[np.clip(i0, 0, len(season) - 1)]
    same = lambda p: (season[np.clip(p, 0, len(season) - 1)] == s0) & (s0 != "")  # noqa: E731
    feats = {}
    for r in RESOURCES:
        arr = panel[r]
        win = []
        for off in range(14):                                      # t0, t0-1, ..., t0-13
            v = _gather(arr, i0 - off)
            v[:, ~same(i0 - off)] = np.nan
            win.append(v)
        W = np.stack(win)                                          # 14 × Z × N
        for k in LAGS:
            feats[f"{r}__lag{k}"] = W[k - 1]
        w7 = W[:7]
        feats[f"{r}__roll7_mean"] = w7.mean(0)
        feats[f"{r}__roll7_std"] = w7.std(0)
        feats[f"{r}__roll14_mean"] = W.mean(0)
        feats[f"{r}__growth_3v7"] = W[:3].mean(0) / (w7.mean(0) + 1.0)
        x = -np.arange(7)[:, None, None]                           # days relative to t0
        xc = x - x.mean()
        feats[f"{r}__trend7"] = (xc * (w7 - w7.mean(0))).sum(0) / (xc ** 2).sum()
        # Season mean to date (all same-season days <= t0).
        cs = np.zeros_like(arr)
        cnt = np.zeros_like(arr)
        for s in set(inputs.season) - {""}:
            idx = np.flatnonzero(inputs.season == s)
            cs[:, idx] = np.nancumsum(arr[:, idx], axis=1)
            cnt[:, idx] = np.cumsum(~np.isnan(arr[:, idx]), axis=1)
        feats[f"{r}__season_mean_to_date"] = _gather(cs, i0) / np.maximum(_gather(cnt, i0), 1)
        sn = _gather(arr, i0 + h - 7)
        sn[:, ~same(i0 + h - 7)] = np.nan
        feats[f"{r}__seasonal_naive"] = sn
        feats[f"{r}__nb_lag1"] = adjacency @ np.nan_to_num(W[0], nan=np.nanmean(W[0]) if np.isfinite(W[0]).any() else 0)
        feats[f"{r}__nb_roll7_mean"] = adjacency @ np.nan_to_num(feats[f"{r}__roll7_mean"], nan=0)
        feats[f"{r}__nb_lag1"] = np.where(np.isnan(W[0]).all(0, keepdims=True), np.nan, feats[f"{r}__nb_lag1"])
        feats[f"{r}__nb_roll7_mean"] = np.where(np.isnan(feats[f"{r}__roll7_mean"]).all(0, keepdims=True), np.nan,
                                                feats[f"{r}__nb_roll7_mean"])
    return feats


# ----------------------------------------------------------------------------- assembly
def build_samples(inputs: ForecastInputs, static: StaticContext, i0: np.ndarray, horizons: list[int],
                  weather_mode: str, noise: dict, weather: pd.DataFrame | None = None,
                  panel: dict | None = None, provided_forecast: pd.DataFrame | None = None,
                  static_factors: dict | None = None, require_valid_target: bool = True) -> pd.DataFrame:
    """Zone × issuance × horizon samples with features and (where known) targets."""
    weather = inputs.weather if weather is None else weather
    panel = inputs.panel if panel is None else panel
    i0 = np.asarray(i0, dtype=int)
    Z = inputs.zone_ids
    obs = observed_weather_features(inputs.cfg, weather, inputs.train_end).set_index("issuance_date")
    ext_dates = pd.DatetimeIndex([inputs.dates[0] + pd.Timedelta(days=int(p)) for p in i0])
    wf_rows = obs.reindex(ext_dates).reset_index().rename(columns={"index": "issuance_date"})
    # WVI per (zone, issuance) uses weather describing <= t0 (Part 2 naming).
    wv_in = pd.DataFrame({"zone_id": np.repeat(Z, len(i0)), "issuance_date": np.tile(ext_dates, len(Z))})
    obs_p2 = wf_rows.set_index("issuance_date")
    for c in OBS_MAP:
        wv_in[c] = obs_p2[c].reindex(wv_in.issuance_date).to_numpy()
    wvi = static.wvi(wv_in, static_factors)
    st = static.static_frame(static_factors)
    frames = []
    for h in horizons:
        valid = inputs.target_valid(i0, h) if require_valid_target else np.ones(len(i0), bool)
        if not valid.any():
            continue
        ii = i0[valid]
        dates0 = ext_dates[valid]
        n = len(ii)
        df = pd.DataFrame({"zone_id": np.repeat(Z, n), "issuance_date": np.tile(dates0, len(Z)),
                           "horizon": h})
        df["target_date"] = df.issuance_date + pd.Timedelta(days=h)
        df["season"] = np.tile(np.where(ii < len(inputs.season), inputs.season[np.clip(ii, 0, len(inputs.season) - 1)], ""), len(Z))
        df["split"] = np.tile(np.where(ii < len(inputs.split), inputs.split[np.clip(ii, 0, len(inputs.split) - 1)], "future"), len(Z))
        for name, arr in demand_features(inputs, panel, ii, h, static.adjacency).items():
            df[name] = arr.ravel()                                 # zone-major, matches repeat/tile
        for r in RESOURCES:
            tgt = _gather(panel[r], ii + h)
            df[f"target_{r}"] = tgt.ravel()
        o = wf_rows.iloc[np.flatnonzero(valid)].reset_index(drop=True)
        o = pd.concat([o] * len(Z), ignore_index=True)
        for src, dst in OBS_MAP.items():
            df[dst] = o[src].to_numpy()
        tw = target_weather(inputs, weather, ii, h, weather_mode, noise, provided_forecast)
        tw = pd.concat([tw] * len(Z), ignore_index=True)
        for c in list(FC_VARS.values()) + ["fc_tmin_change_c"]:
            df[c] = tw[c].to_numpy()
        frames.append(df)
    if not frames:
        raise ValueError("no valid forecast samples for the requested issuance dates/horizons")
    df = pd.concat(frames, ignore_index=True)
    df = df.merge(st, on="zone_id", how="left").merge(wvi, on=["zone_id", "issuance_date"], how="left").copy()
    t = df.target_date
    df["target_dow"] = t.dt.dayofweek
    df["target_is_weekend"] = (df.target_dow >= 5).astype(int)
    df["target_month"] = t.dt.month
    start = pd.to_datetime(np.where(t.dt.month >= 7, t.dt.year, t.dt.year - 1).astype(str) + "-11-01")
    df["target_day_of_season"] = (t - start).dt.days + 1
    df["dos_sin"] = np.sin(2 * np.pi * df.target_day_of_season / 120)
    df["dos_cos"] = np.cos(2 * np.pi * df.target_day_of_season / 120)
    df["dow_sin"] = np.sin(2 * np.pi * df.target_dow / 7)
    df["dow_cos"] = np.cos(2 * np.pi * df.target_dow / 7)
    df["weather_mode"] = weather_mode
    return df.sort_values(["issuance_date", "horizon", "zone_id"]).reset_index(drop=True)
