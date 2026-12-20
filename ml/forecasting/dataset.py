"""Forecasting inputs: continuous calendar panels, season/split labels and the forecast-sample timeline.

Timeline for one sample
-----------------------
issuance_date t0 : forecast issued at end of day t0 (23:59 IST)
available        : demand for dates <= t0 (same winter season), observed weather <= t0,
                   static zone data, and a weather forecast for t0+1..t0+h
target_date      : t0 + h days, with h in {1, 2, 3} (24/48/72 h)
validity         : target in the same winter season AND the same Part 1 split as t0;
                   t0 has >= min_history_days of same-season history
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import yaml

from ml.preprocessing.common import PROJECT_ROOT, load_config
from ml.preprocessing.pipeline import clean_demand
from ml.preprocessing.synthetic import winter_season
from ml.preprocessing.weather import clean_weather

RESOURCES = ["blankets", "food_packages", "warm_clothing", "shelter_beds"]


def load_fcfg(path: str | Path | None = None) -> dict:
    path = Path(path) if path else PROJECT_ROOT / "configs" / "forecasting_config.yaml"
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    with open(path, encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)
    cfg["_config_path"] = str(path)
    return cfg


@dataclass
class ForecastInputs:
    fcfg: dict
    cfg: dict                                   # Part 1 data config
    weather: pd.DataFrame                       # cleaned, continuous daily (date: Timestamp)
    demand: pd.DataFrame                        # cleaned long demand (zone_id, date, season, *_demand)
    zones: gpd.GeoDataFrame
    demographics: pd.DataFrame
    split_ranges: dict
    zone_ids: np.ndarray = field(init=False)
    dates: pd.DatetimeIndex = field(init=False)
    panel: dict = field(init=False)             # resource -> (n_zones, n_dates) float array, NaN = no data
    season: np.ndarray = field(init=False)      # per date: "2023-24" or "" (non-winter)
    split: np.ndarray = field(init=False)       # per date: train/validation/test

    def __post_init__(self) -> None:
        self.zone_ids = np.array(sorted(self.zones.zone_id))
        start = min(self.weather.date.min(), self.demand.date.min())
        end = max(self.weather.date.max(), self.demand.date.max())
        self.dates = pd.date_range(start, end, freq="D")
        self.date_pos = {d: i for i, d in enumerate(self.dates)}
        self.panel = {}
        for r in RESOURCES:
            p = self.demand.pivot(index="zone_id", columns="date", values=f"{r}_demand")
            self.panel[r] = p.reindex(index=self.zone_ids, columns=self.dates).to_numpy(dtype=float)
        winter = pd.Series(self.dates).dt.month.isin(self.cfg["weather"]["winter_months"]).to_numpy()
        seas = winter_season(pd.Series(self.dates)).to_numpy()
        has_demand = ~np.all(np.isnan(self.panel[RESOURCES[0]]), axis=0)
        self.season = np.where(winter & has_demand, seas, "")
        tr_end = pd.Timestamp(self.split_ranges["train"][1])
        va_end = pd.Timestamp(self.split_ranges["validation"][1])
        self.split = np.where(self.dates <= tr_end, "train", np.where(self.dates <= va_end, "validation", "test"))
        # Day within season (1 = 1 Nov), 0 outside winter.
        dos = np.zeros(len(self.dates), dtype=int)
        for s in set(self.season) - {""}:
            idx = np.flatnonzero(self.season == s)
            dos[idx] = idx - idx[0] + 1
        self.day_of_season = dos

    @classmethod
    def load(cls, fcfg: dict | None = None) -> "ForecastInputs":
        fcfg = fcfg or load_fcfg()
        cfg = load_config()
        root = PROJECT_ROOT
        need = ["data/raw/weather_history.csv", "data/synthetic/resource_demand.csv",
                "data/processed/zones.geojson", "data/processed/demographics.csv", "data/processed/data_manifest.json"]
        missing = [n for n in need if not (root / n).exists()]
        if missing:
            raise FileNotFoundError(f"Part 1 outputs missing: {missing}; run scripts/run_data_pipeline.py")
        weather, _ = clean_weather(pd.read_csv(root / "data/raw/weather_history.csv"))
        zones = gpd.read_file(root / "data/processed/zones.geojson")
        demand, _ = clean_demand(pd.read_csv(root / "data/synthetic/resource_demand.csv"), set(zones.zone_id))
        manifest = json.loads((root / "data/processed/data_manifest.json").read_text())
        return cls(fcfg, cfg, weather, demand, zones, pd.read_csv(root / "data/processed/demographics.csv"),
                   manifest["master"]["split_date_ranges"])

    # ------------------------------------------------------------------ timeline helpers
    @property
    def train_end(self) -> pd.Timestamp:
        return pd.Timestamp(self.split_ranges["train"][1])

    def issuance_positions(self, splits: tuple[str, ...] | None = None) -> np.ndarray:
        """Calendar positions of valid issuance dates (enough same-season history)."""
        ok = (self.season != "") & (self.day_of_season >= self.fcfg["min_history_days"])
        if splits:
            ok &= np.isin(self.split, splits)
        return np.flatnonzero(ok)

    def target_valid(self, i0: np.ndarray, h: int) -> np.ndarray:
        """Target date exists, is in the SAME season and the SAME split as the issuance date."""
        it = i0 + h
        inside = it < len(self.dates)
        itc = np.where(inside, it, 0)
        return inside & (self.season[itc] == self.season[i0]) & (self.split[itc] == self.split[i0]) & \
            (self.season[i0] != "")
