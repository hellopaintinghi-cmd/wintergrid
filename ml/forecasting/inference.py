"""ForecastEngine: the reusable, backend-independent inference interface (no retraining, no credentials).

    engine = ForecastEngine.load()
    engine.forecast_all_zones(horizons=[24, 48, 72])                 # demo issuance (config) or issuance_date=...
    engine.forecast_zone("Z09", horizon=24)
    engine.estimate_shortages(inventory_snapshot=None, horizon=72)   # None → Part 1 synthetic snapshot
    engine.simulate_scenario({"temperature_delta_c": -4, "duration_days": 3})
    engine.explain_forecast("Z09", horizon=48, resource="blankets")
    engine.export_geojson(horizon=72)
    engine.forecast_live()                                            # Open-Meteo forecast, offline fallback

Units: blankets, food packages, clothing items = counts per day; shelter_beds = occupied beds on the
target night (occupancy; never summed over days).
"""
from __future__ import annotations

import copy
import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from ml.preprocessing.common import PROJECT_ROOT

from . import shortages as SH
from . import uncertainty as U
from .dataset import RESOURCES, ForecastInputs, load_fcfg
from .explainability import GROUP_LABEL, explain_row, shap_values
from .features import FC_VARS, StaticContext, build_samples, forecast_noise
from .models import load_model, predict

log = logging.getLogger("wintergrid.forecasting")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
HORIZON_HOURS = {24: 1, 48: 2, 72: 3}
DISCLAIMER = ("Forecasts are trained on SYNTHETIC demand and partly synthetic zone data for a demonstration grid "
              "of Prayagraj. They are decision support, not validated predictions of real need. Shortage figures "
              "depend on the supplied inventory snapshot and do not allocate resources. Human coordinators decide.")


def _num(v):
    if v is None:
        return None
    if isinstance(v, (bool, np.bool_)):
        return bool(v)
    try:
        f = float(v)
    except (TypeError, ValueError):
        return v
    return None if not np.isfinite(f) else round(f, 2)


class ForecastEngine:
    def __init__(self, fcfg: dict, inputs: ForecastInputs, static: StaticContext, models: dict, fallback: dict,
                 calibration: dict, schema: dict, metadata: dict):
        self.fcfg, self.inputs, self.static = fcfg, inputs, static
        self.models, self.fallback, self.calibration = models, fallback, calibration
        self.schema, self.metadata = schema, metadata
        self.version = metadata["version"]
        self.noise = forecast_noise(inputs, fcfg["random_seed"])
        self.zone_names = inputs.zones.set_index("zone_id").zone_name.to_dict()
        self.quantiles = calibration["quantiles"]

    # ------------------------------------------------------------------ loading
    @classmethod
    def load(cls, config_path: str | None = None, artifact_dir: str | Path | None = None) -> "ForecastEngine":
        fcfg = load_fcfg(config_path)
        adir = Path(artifact_dir) if artifact_dir else PROJECT_ROOT / fcfg["paths"]["artifacts"]
        try:
            meta = json.loads((adir / "metadata.json").read_text())
            cal = json.loads((adir / "calibration.json").read_text())
            schema = json.loads((adir / "feature_schema.json").read_text())
        except FileNotFoundError as e:
            raise FileNotFoundError(f"forecasting artifacts missing in {adir}; run scripts/train_forecasting.py") from e
        models, fallback = {}, {}
        for r in RESOURCES:
            m = meta["models"][r]
            models[r] = (m["family"], load_model(m["family"], adir / m["file"]), m["features"])
            f = meta["models"][f"fallback_{r}"]
            fallback[r] = (f["family"], load_model(f["family"], adir / f["file"]), f["features"])
        inputs = ForecastInputs.load(fcfg)
        return cls(fcfg, inputs, StaticContext(inputs), models, fallback, cal, schema, meta)

    # ------------------------------------------------------------------ validation helpers
    def _horizons(self, horizons) -> list[int]:
        hs = [horizons] if isinstance(horizons, (int, np.integer)) else list(horizons)
        bad = [h for h in hs if h not in HORIZON_HOURS]
        if bad or not hs:
            raise ValueError(f"horizon(s) {bad or hs} not supported; use hours from {sorted(HORIZON_HOURS)}")
        return hs

    def _zone(self, z: str) -> str:
        if not isinstance(z, str) or z.upper() not in self.zone_names:
            raise ValueError(f"unknown zone_id {z!r}; valid ids Z01–Z{len(self.zone_names):02d}")
        return z.upper()

    def _resources(self, resources) -> list[str]:
        rs = RESOURCES if resources is None else ([resources] if isinstance(resources, str) else list(resources))
        bad = [r for r in rs if r not in RESOURCES]
        if bad:
            raise ValueError(f"unknown resource(s) {bad}; supported: {RESOURCES}")
        return rs

    def default_issuance(self) -> str:
        return self.fcfg["demo"]["issuance_date"]

    def _issuance(self, d: str | None) -> pd.Timestamp:
        d = d or self.default_issuance()
        if not isinstance(d, str) or not DATE_RE.match(d):
            raise ValueError(f"issuance_date must be 'YYYY-MM-DD', got {d!r}")
        return pd.Timestamp(d)

    # ------------------------------------------------------------------ core forecasting
    def _frame(self, issuance: pd.Timestamp, horizons_d: list[int], weather_mode: str,
               weather: pd.DataFrame | None = None, provided: pd.DataFrame | None = None,
               panel: dict | None = None, static_factors: dict | None = None) -> pd.DataFrame:
        i0 = np.array([(issuance - self.inputs.dates[0]).days])
        if i0[0] < 14:
            raise ValueError("issuance date precedes available weather history")
        w = self.inputs.weather if weather is None else weather
        if issuance > w.date.max():
            raise KeyError(f"no observed weather up to {issuance.date()} (have ≤ {w.date.max().date()}); "
                           "use forecast_live() or pass recent observed weather")
        return build_samples(self.inputs, self.static, i0, horizons_d, weather_mode, self.noise, weather=w,
                             panel=panel, provided_forecast=provided, static_factors=static_factors,
                             require_valid_target=False)

    def _predict_frame(self, X: pd.DataFrame, weather_mode: str, resources: list[str],
                       demand_scale: float = 1.0) -> pd.DataFrame:
        cal_mode = "persistence" if weather_mode == "persistence" else "simulated_forecast"
        med = self.schema["training_medians"]
        ood_r = self.schema["ood_ranges"]
        warnings_common = []
        Xi = X.copy()
        wcols = [c for c in Xi.columns if c.startswith(("obs_", "fc_"))]
        miss_w = Xi[wcols].isna().any(axis=1)
        if miss_w.any():
            for c in wcols:
                Xi[c] = Xi[c].fillna(med.get(c, np.nan))
            warnings_common.append("missing weather inputs imputed with training medians")
        ood = np.zeros(len(Xi), bool)
        ood_feats = [[] for _ in range(len(Xi))]
        for c, (lo, hi) in ood_r.items():
            if c in Xi:
                bad = ((Xi[c] < lo) | (Xi[c] > hi)).to_numpy()
                ood |= bad
                for i in np.flatnonzero(bad):
                    ood_feats[i].append(c)
        infl = np.where(ood, self.fcfg["uncertainty"]["ood_interval_inflation"], 1.0)
        rows = []
        for r in resources:
            fam, model, feats = self.models[r]
            hist_ok = Xi[[f"{r}__lag1", f"{r}__roll7_mean", f"{r}__lag14"]].notna().all(axis=1).to_numpy()
            pred = np.zeros(len(Xi))
            cal_used = np.empty(len(Xi), dtype=object)
            if hist_ok.any():
                pred[hist_ok] = predict(model, Xi.loc[hist_ok, feats])
            if (~hist_ok).any():
                ffam, fmodel, ffeats = self.fallback[r]
                pred[~hist_ok] = predict(fmodel, Xi.loc[~hist_ok, ffeats])
            pred = pred * demand_scale
            lo = np.zeros(len(Xi)); mid = np.zeros(len(Xi)); up = np.zeros(len(Xi))
            for mask, cal in ((hist_ok, self.calibration["models"][r][cal_mode]), (~hist_ok, self.calibration["fallback"][r])):
                if mask.any():
                    iv = U.intervals(pred[mask], Xi.horizon.to_numpy()[mask], cal, self.quantiles, infl[mask])
                    lo[mask], mid[mask], up[mask] = iv["lower"], iv["median"], iv["upper"]
            spec = self.fcfg["resources"][r]
            for i in range(len(Xi)):
                x = Xi.iloc[i]
                w = list(warnings_common) if miss_w.iloc[i] else []
                if not hist_ok[i]:
                    w.append("insufficient same-season demand history: no-history fallback model used (lower accuracy)")
                if ood[i]:
                    w.append(f"inputs outside training range ({', '.join(ood_feats[i])}); interval widened "
                             f"×{self.fcfg['uncertainty']['ood_interval_inflation']}, treat as low confidence")
                if demand_scale != 1.0:
                    w.append(f"assumption-based population adjustment ×{demand_scale:.2f} applied")
                rows.append({
                    "zone_id": x.zone_id, "zone_name": self.zone_names[x.zone_id], "resource": r,
                    "unit": spec["unit"], "resource_kind": spec["kind"],
                    "issuance_date": x.issuance_date.strftime("%Y-%m-%d"),
                    "issuance_timestamp": f"{x.issuance_date.strftime('%Y-%m-%d')}T{self.fcfg['issuance_time_local']}:00+05:30",
                    "target_date": x.target_date.strftime("%Y-%m-%d"), "horizon": int(x.horizon),
                    "horizon_hours": int(x.horizon) * 24,
                    "point": float(pred[i]), "lower": float(lo[i]), "median": float(mid[i]), "upper": float(up[i]),
                    "last_observed": x.get(f"{r}__lag1"),
                    "wvi_score": float(x.wvi_score), "model_used": (fam if hist_ok[i] else "fallback_xgboost_no_history"),
                    "weather_mode": weather_mode, "history_available": bool(hist_ok[i]), "ood_flag": bool(ood[i]),
                    "warnings": w})
        return pd.DataFrame(rows)

    def _forecast_df(self, issuance_date=None, horizons=(24, 48, 72), resources=None, weather_mode=None,
                     weather_forecast: pd.DataFrame | None = None, weather=None, panel=None, static_factors=None,
                     demand_scale: float = 1.0) -> tuple[pd.DataFrame, pd.DataFrame]:
        hs = self._horizons(horizons)
        rs = self._resources(resources)
        iss = self._issuance(issuance_date)
        if weather_forecast is not None:
            mode = "provided"
        else:
            mode = weather_mode or self.fcfg["operational_weather_mode"]
            if mode not in ("simulated_forecast", "persistence"):
                raise ValueError("weather_mode must be 'simulated_forecast' or 'persistence' (oracle is experiment-only)")
            w = self.inputs.weather if weather is None else weather
            if mode == "simulated_forecast" and (iss + pd.Timedelta(days=3)) > w.date.max():
                mode = "persistence"        # no truth to simulate a forecast from → documented fallback
        X = self._frame(iss, [HORIZON_HOURS[h] for h in hs], mode, weather, weather_forecast, panel, static_factors)
        return self._predict_frame(X, mode, rs, demand_scale), X

    def meta(self, **extra) -> dict:
        return {"model_version": self.version, "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "data_status": "simulation_based", "interval": "P10–P90 scaled split-conformal (calibrated on simulated validation data)",
                "units": {r: v["unit"] for r, v in self.fcfg["resources"].items()},
                "disclaimer": DISCLAIMER, **extra}

    @staticmethod
    def _records(df: pd.DataFrame) -> list[dict]:
        out = []
        for _, r in df.iterrows():
            rec = {k: _num(v) if k not in ("warnings",) else v for k, v in r.items()}
            out.append(rec)
        return out

    # ------------------------------------------------------------------ public API
    def forecast_all_zones(self, horizons=(24, 48, 72), issuance_date: str | None = None, resources=None,
                           weather_mode: str | None = None, weather_forecast: pd.DataFrame | None = None) -> dict:
        df, _ = self._forecast_df(issuance_date, horizons, resources, weather_mode, weather_forecast)
        return {"meta": self.meta(issuance_date=df.issuance_date.iloc[0], weather_mode=df.weather_mode.iloc[0]),
                "forecasts": self._records(df)}

    def forecast_zone(self, zone_id: str, horizon: int = 24, issuance_date: str | None = None, resources=None,
                      weather_mode: str | None = None) -> dict:
        z = self._zone(zone_id)
        df, _ = self._forecast_df(issuance_date, [horizon], resources, weather_mode)
        df = df[df.zone_id == z]
        return {"meta": self.meta(issuance_date=df.issuance_date.iloc[0]), "zone_id": z,
                "zone_name": self.zone_names[z], "forecasts": self._records(df)}

    def forecast_batch(self, requests: list[dict]) -> dict:
        """[{zone_id, horizon, issuance_date?}] — each issuance date is computed once."""
        cache, out = {}, []
        for q in requests:
            z = self._zone(q["zone_id"])
            iss = q.get("issuance_date") or self.default_issuance()
            if iss not in cache:
                cache[iss] = self._forecast_df(iss, (24, 48, 72))[0]
            h = self._horizons(q.get("horizon", 24))[0]
            d = cache[iss]
            out += self._records(d[(d.zone_id == z) & (d.horizon_hours == h)])
        return {"meta": self.meta(n=len(out)), "forecasts": out}

    def estimate_shortages(self, inventory_snapshot: dict | None = None, horizon: int = 72,
                           issuance_date: str | None = None, forecasts: pd.DataFrame | None = None) -> dict:
        H = HORIZON_HOURS[self._horizons(horizon)[0]]
        fc = forecasts if forecasts is not None else self._forecast_df(issuance_date, (24, 48, 72))[0]
        snap = inventory_snapshot or SH.default_snapshot(self.static.part1.centres, self.static.part1.shelters)
        sh = SH.assess(fc, copy.deepcopy(snap), self.inputs.zones, self.fcfg, list(range(1, H + 1)), self.zone_names)
        sh = sh[sh.horizon_days == H]
        return {"meta": self.meta(issuance_date=fc.issuance_date.iloc[0], horizon_hours=H * 24,
                                  inventory_source=snap.get("source", "user_supplied"),
                                  note="Shortages are conditional on the inventory snapshot; allocation is Part 4."),
                "summary": SH.summarize(sh), "shortages": self._records(sh)}

    def explain_forecast(self, zone_id: str, horizon: int = 24, resource: str = "blankets",
                         issuance_date: str | None = None) -> dict:
        z, r = self._zone(zone_id), self._resources(resource)[0]
        df, X = self._forecast_df(issuance_date, [horizon], [r])
        row = df[df.zone_id == z].iloc[0]
        xi = X[X.zone_id == z]
        fam, model, feats = self.models[r] if row.history_available else self.fallback[r]
        phi, base = shap_values(model, fam, xi[feats], self.schema["training_medians"], r)
        ex = explain_row(phi.iloc[0], xi.iloc[0], r, phi.attrs["space"])
        grp = ex["group_contributions"]
        lead = max(grp, key=lambda g: abs(grp[g]))
        trend = xi.iloc[0][f"{r}__trend7"]
        text = (f"{self.zone_names[z]}: {row.point:.0f} {row.unit} forecast for {row.target_date} "
                f"({row.horizon_hours} h ahead; P10–P90 {row.lower:.0f}–{row.upper:.0f}). Largest attribution: "
                f"{GROUP_LABEL.get(lead, lead)}. Last observed {row.last_observed:.0f}/day, 7-day trend "
                f"{trend:+.1f}/day; forecast min temperature {xi.iloc[0]['fc_temp_min_c']:.1f} °C "
                f"(observed {xi.iloc[0]['obs_temp_min_c']:.1f} °C at issuance); WVI {row.wvi_score:.1f}. "
                "Attributions are model associations, not causal effects.") if row.history_available else \
            (f"{self.zone_names[z]}: fallback forecast {row.point:.0f} {row.unit} (no recent demand history).")
        return {"meta": self.meta(), "forecast": self._records(pd.DataFrame([row]))[0], **ex, "explanation": text,
                "weather_signals": {k: _num(xi.iloc[0][k]) for k in ("obs_temp_min_c", "obs_apparent_temp_mean_c",
                                                                      "obs_consecutive_cold_days", "fc_temp_min_c",
                                                                      "fc_apparent_temp_mean_c", "fc_tmin_change_c")},
                "demand_trend": {k: _num(xi.iloc[0][f"{r}__{k}"]) for k in ("lag1", "lag7", "roll7_mean", "trend7", "growth_3v7")}}

    def simulate_scenario(self, scenario: dict, issuance_date: str | None = None,
                          inventory_snapshot: dict | None = None) -> dict:
        from .scenarios import run_scenario
        return run_scenario(self, scenario, issuance_date, inventory_snapshot)

    def export_geojson(self, horizon: int = 72, issuance_date: str | None = None, path: str | Path | None = None,
                       scenario_id: str = "baseline", forecasts: pd.DataFrame | None = None,
                       shortages: pd.DataFrame | None = None) -> dict:
        from .spatial import forecast_geodataframe, write_geojson
        H = HORIZON_HOURS[self._horizons(horizon)[0]]
        fc = forecasts if forecasts is not None else self._forecast_df(issuance_date, (24, 48, 72))[0]
        if shortages is None:
            snap = SH.default_snapshot(self.static.part1.centres, self.static.part1.shelters)
            shortages = SH.assess(fc, snap, self.inputs.zones, self.fcfg, [H], self.zone_names)
        g = forecast_geodataframe(self.inputs.zones, fc, shortages,
                                  {"scenario_id": scenario_id, "issuance_date": fc.issuance_date.iloc[0],
                                   "forecast_generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                   "model_version": self.version, "data_provenance":
                                   "demo grid zones (not official wards); SYNTHETIC demand; real ERA5 weather + OSM roads"})
        out = Path(path) if path else PROJECT_ROOT / self.fcfg["paths"]["outputs"] / "_tmp.geojson"
        write_geojson(g, out)
        fcoll = json.loads(out.read_text())
        if path is None:
            out.unlink()
        fcoll["metadata"] = self.meta(horizon_hours=H * 24, scenario_id=scenario_id)
        return fcoll

    def forecast_live(self, use_network: bool = True, offline_delta_c: float = 0.0, adapter=None) -> dict:
        """Forecast from a REAL upcoming weather forecast. Demand history after Feb 2026 does not exist in
        the synthetic data, so the no-history fallback models are used (stated in every record)."""
        from .weather_adapter import OpenMeteoForecastAdapter, WeatherForecastError, offline_scenario
        city = self.inputs.cfg["city"]
        fc = None
        if use_network:
            try:
                ad = adapter or OpenMeteoForecastAdapter(self.fcfg, city["latitude"], city["longitude"], city["timezone"])
                fc = ad.fetch(days=4)
            except WeatherForecastError as e:
                log.warning("live forecast unavailable (%s); using offline scenario", e)
        if fc is None:
            w = self.inputs.weather
            jan = w[w.date.dt.month == 1].median(numeric_only=True)
            today = pd.Timestamp(datetime.now().date())
            fc = offline_scenario(today, {c: float(jan[c]) for c in FC_VARS if c in jan} |
                                  {"temp_mean_c": float(jan["temp_mean_c"])}, offline_delta_c)
        t = fc.table
        issuance = t.date.min()
        # Build an extended weather table: history + forecast days (day 0 is treated as the latest observation).
        hist = self.inputs.weather
        recent = hist[hist.date < issuance]
        filler = []
        if recent.date.max() < issuance - pd.Timedelta(days=1):    # gap between archive and today
            gap = pd.date_range(recent.date.max() + pd.Timedelta(days=1), issuance - pd.Timedelta(days=1))
            day0 = t.iloc[0]
            filler = [{"date": d, **{c: day0.get(c) for c in t.columns if c != "date"}} for d in gap]
        ext = pd.concat([recent, pd.DataFrame(filler), t], ignore_index=True)
        for c in hist.columns:
            if c not in ext:
                ext[c] = np.nan
        num = [c for c in hist.columns if c not in ("date", "city", "source", "data_type")]
        ext[num] = ext[num].astype(float).interpolate(limit_direction="both")
        df, _ = self._forecast_df(issuance.strftime("%Y-%m-%d"), (24, 48, 72), None, None, t, weather=ext)
        df["warnings"] = [w + ([] if fc.source != "offline_scenario" else ["HYPOTHETICAL offline weather scenario"]) +
                          ([f"days before {issuance.date()} without archived weather were filled from the forecast's first day"]
                           if filler else []) for w in df.warnings]
        return {"meta": self.meta(issuance_date=issuance.strftime("%Y-%m-%d"), weather=fc.to_dict()),
                "forecasts": self._records(df)}
