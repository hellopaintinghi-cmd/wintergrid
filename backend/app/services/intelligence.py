"""Adapters around the Part 2-4 engines. Engines load once per process, on first use; nothing is retrained.

Live operational data (stock, requests, volunteers) always comes from the datastore, never from the caller.
"""
from __future__ import annotations

import copy
import dataclasses
import os
import shutil
import tempfile
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from ..errors import NotFound, Starting, Unprocessable

PLAN_RESOURCES = ("blankets", "food_packages", "warm_clothing")
DEMAND_SOURCES = ("requests_and_forecast", "requests_only", "forecast_only")


def free(i: dict) -> int:
    """Units a new plan may use."""
    return max(0, int(i["available"] - i["pending_loss"]))


class _Cache:
    def __init__(self, size: int = 64, ttl: float = 900):
        self.d, self.size, self.ttl = OrderedDict(), size, ttl

    def get(self, key: str, fn):
        hit = self.d.get(key)
        if hit and time.monotonic() - hit[0] < self.ttl:
            return hit[1]
        v = fn()
        self.d[key] = (time.monotonic(), v)
        while len(self.d) > self.size:
            self.d.popitem(last=False)
        return v


class Intelligence:
    def __init__(self):
        self._lock, self._opt, self.cache, self.load_seconds = threading.RLock(), None, _Cache(), None
        self._loading, self._load = threading.Lock(), None
        self.load_wait: float | None = None                 # seconds; None waits as long as it takes (workers, local server)

    @property
    def opt(self):
        """The engines. A new Lambda may read them slowly from the image, so loading runs in its own thread: a request that
        waits longer than `load_wait` gets a 503 to repeat, and loading continues with the next request instead of starting again."""
        if self._opt is not None:
            return self._opt
        with self._loading:
            if self._opt is None and (self._load is None or self._load.done() and self._load.exception()):
                pool = ThreadPoolExecutor(1, thread_name_prefix="engines")
                self._load = pool.submit(self._load_engines)
                pool.shutdown(wait=False)
            job = self._load
        try:
            return self._opt or job.result(self.load_wait)
        except TimeoutError:
            if job.done():                                  # the load itself failed with a timeout
                raise
            raise Starting("the forecasting models are still starting; repeat the request") from None

    def _load_engines(self):
        from optimization import OptimizationEngine
        t = time.perf_counter()
        opt = OptimizationEngine.load()
        if opt.cache and not os.access(opt.cache.parent, os.W_OK):      # Lambda images are read-only
            tmp = Path(tempfile.gettempdir()) / "travel_matrix.npz"
            if opt.cache.exists():
                tmp.unlink(missing_ok=True)         # /tmp can survive a restart of the function
                shutil.copyfile(opt.cache, tmp)     # without the read-only mode of the original
            opt.cache = tmp
        if self.load_wait is not None:
            opt.fe.forecast_all_zones((24, 48, 72), None)               # reads the model libraries now, not in the first request
        self.load_seconds = round(time.perf_counter() - t, 2)
        self._opt = opt
        return opt

    @property
    def fe(self):
        return self.opt.fe

    @property
    def ve(self):
        return self.fe.static.vengine

    def loaded(self) -> bool:
        return self._opt is not None

    def _call(self, fn, *a, **k) -> Any:
        """The engines are not thread-safe; invalid input becomes a 422, never a stack trace."""
        with self._lock:
            try:
                return fn(*a, **k)
            except KeyError as e:
                raise NotFound(str(e.args[0]) if e.args else "not found") from None
            except ValueError as e:
                raise Unprocessable(str(e)[:400], code="INVALID_ENGINE_INPUT") from None

    def _cached(self, key, fn, *a, **k):
        with self._lock:
            return self.cache.get(repr(key), lambda: self._call(fn, *a, **k))

    def zone(self, zone_id: str) -> str:
        if zone_id not in self.fe.zone_names:
            raise NotFound(f"unknown zone {zone_id}")
        return zone_id

    # ------------------------------------------------------------------ vulnerability
    def vulnerability(self, date: str = "normal_winter") -> dict:
        return self._cached(("v", date), self.ve.score_all_zones, date)

    def vulnerability_zone(self, z: str, date: str = "normal_winter") -> dict:
        return self._cached(("vz", self.zone(z), date), self.ve.explain_zone, z, date)

    def vulnerability_batch(self, reqs: list[dict]) -> dict:
        return self._call(self.ve.score_batch, reqs)

    def vulnerability_map(self, date: str = "normal_winter") -> dict:
        return self._cached(("vm", date), self._via_tmp, self.ve.export_geojson, date=date)

    @staticmethod
    def _via_tmp(fn, **k) -> dict:
        with tempfile.TemporaryDirectory() as d:
            return fn(path=Path(d) / "x.geojson", **k)

    # ------------------------------------------------------------------ forecasts
    def frame(self, issuance: str | None = None, scenario: dict | None = None, live: bool = False):
        """Forecast table for planning: demo date, what-if scenario or live weather."""
        if live:
            import pandas as pd
            r = self._live()
            df = pd.DataFrame(copy.deepcopy(r["forecasts"]))
            return df, r["meta"].get("weather")
        if scenario:
            return self._cached(("sf", issuance, sorted(scenario.items())), self.fe.simulate_scenario, scenario, issuance)["_frames"]["forecast"], None
        return self._cached(("f", issuance), self.fe._forecast_df, issuance, (24, 48, 72))[0], None

    def _live(self) -> dict:
        def run():
            from ml.forecasting.weather_adapter import OpenMeteoForecastAdapter
            city = self.fe.inputs.cfg["city"]
            ad = OpenMeteoForecastAdapter(self.fe.fcfg, city["latitude"], city["longitude"], city["timezone"], cache_dir=Path(tempfile.gettempdir()) / "wintergrid_weather")
            return self.fe.forecast_live(adapter=ad)
        return self._cached(("live",), run)

    def forecasts(self, issuance: str | None = None, live: bool = False) -> dict:
        if live:
            return self._live()
        return self._cached(("fa", issuance), self.fe.forecast_all_zones, (24, 48, 72), issuance)

    def explain_forecast(self, z: str, horizon: int, resource: str, issuance: str | None) -> dict:
        return self._cached(("fe", self.zone(z), horizon, resource, issuance), self.fe.explain_forecast, z, horizon, resource, issuance)

    def forecast_map(self, horizon: int, issuance: str | None = None, scenario: dict | None = None) -> dict:
        fc, _ = self.frame(issuance, scenario)
        return self._cached(("fm", horizon, issuance, sorted((scenario or {}).items())), self._via_tmp, self.fe.export_geojson, horizon=horizon,
                            issuance_date=issuance, forecasts=fc, scenario_id=(scenario or {}).get("id", "baseline"))

    def scenario(self, sc: dict, issuance: str | None, state: dict) -> dict:
        r = self._call(self.fe.simulate_scenario, sc, issuance, self._sites(state))     # shortages on current stock, so never cached
        return {k: v for k, v in r.items() if not k.startswith("_")}

    def simulate(self, sc: dict, issuance: str | None, state: dict) -> dict:
        """One hypothetical situation for need, shortages and vulnerability. Changes nothing."""
        v = {k: x for k, x in sc.items() if k in ("id", "temperature_delta_c", "duration_days", "wind_delta_kmh", "shelter_capacity_factor")}
        v |= {"blanket_inventory_factor": sc.get("inventory_factor", 1), "additional_blankets": sc.get("additional_inventory", {}).get("blankets", 0)}
        return {"forecast": self.scenario(sc, issuance, state), "vulnerability": self.vulnerability_scenario(v)}

    def vulnerability_scenario(self, sc: dict) -> dict:
        return self._cached(("vs", sorted(sc.items())), self.ve.simulate_scenario, sc)

    def shortages(self, state: dict, horizon: int = 72, issuance: str | None = None, forecasts=None) -> dict:
        """Part 3 shortage view (5 km service radius) on CURRENT stock and bed capacity from the datastore."""
        return self._call(self.fe.estimate_shortages, self._sites(state), horizon, issuance, forecasts)

    @staticmethod
    def _sites(state: dict) -> dict:
        sites = [{"site_id": c["centre_id"], "type": "donation_centre", "latitude": c["latitude"], "longitude": c["longitude"],
                  "stock": {r: float(state["inventory"][c["centre_id"]][r]["available"]) for r in PLAN_RESOURCES}, "reserved": {}} for c in state["centres"]]
        sites += [{"site_id": s["shelter_id"], "type": "shelter", "latitude": s["latitude"], "longitude": s["longitude"],
                   "stock": {"shelter_beds": float(s["capacity_beds"])}, "reserved": {}} for s in state["shelters"]]
        return {"sites": sites, "incoming": [], "zone_assignments": None, "source": "operational_datastore"}

    def what_if(self, state: dict, sc: dict | None) -> dict:
        """Copy of the operational state with the scenario's stock and bed changes (same rules as the forecast scenarios)."""
        if not sc:
            return state
        from ml.forecasting.scenarios import modified_snapshot, validate
        new = {x["site_id"]: x["stock"] for x in self._call(lambda: modified_snapshot(self._sites(state), validate(dict(sc))))["sites"]}
        st = {**state, "inventory": copy.deepcopy(state["inventory"])}
        for c, by in st["inventory"].items():
            for r in PLAN_RESOURCES:
                by[r]["available"] = int(new[c][r])
        st["shelters"] = [{**s, "capacity_beds": max(int(new[s["shelter_id"]]["shelter_beds"]), s["current_occupancy"])} for s in state["shelters"]]
        return st

    def history(self, resource: str, zone_id: str | None, days: int) -> dict:
        """Recorded (synthetic) daily demand and real minimum temperature up to the demo forecast date, never beyond it."""
        import pandas as pd
        end = self.fe._issuance(None)
        d, w = self.fe.inputs.demand, self.fe.inputs.weather
        d = d[(d.date <= end) & (d.date > end - pd.Timedelta(days=days))]
        if zone_id:
            d = d[d.zone_id == self.zone(zone_id)]
        t = w.set_index("date").temp_min_c
        g = d.groupby("date")[f"{resource}_demand"].sum()
        return {"resource": resource, "zone_id": zone_id, "issuance_date": f"{end:%Y-%m-%d}", "demand_data_type": "synthetic", "weather_data_type": "real (ERA5 reanalysis)",
                "days": [{"date": f"{k:%Y-%m-%d}", "demand": float(v), "temp_min_c": round(float(t[k]), 1) if k in t.index else None} for k, v in g.items()]}

    def population(self, zone_id: str) -> dict:
        r = self.fe.inputs.demographics.set_index("zone_id").loc[self.zone(zone_id)]
        return {**{k: int(r[k]) for k in ("population", "elderly_population", "homeless_population", "low_income_households", "outdoor_workers")}, "area_km2": float(r["area_km2"]), "data_type": str(r["population_data_type"])}

    def community_points(self) -> list[dict]:
        c = self.opt.builder.cdp
        return [{"destination_id": f"CDP-{z}", "zone_id": z, "latitude": round(float(r.latitude), 6), "longitude": round(float(r.longitude), 6), "data_type": "hypothetical"} for z, r in c.iterrows()]

    # ------------------------------------------------------------------ planning
    def snapshot(self, state: dict, horizon: int, demand_mode: str, demand_source: str, forecasts, scenario_id: str):
        """Planning snapshot from live operations.

        Stock: currently available units only (reserved and in-transit stock is already excluded).
        Shelters: outstanding verified requests minus loads already on the way. Community points: forecast minus the
        zone's shelter requests minus loads planned or delivered there under active plans.
        """
        if demand_source not in DEMAND_SOURCES:
            raise Unprocessable(f"demand_source must be one of {DEMAND_SOURCES}")
        inv = {c["centre_id"]: {"stock": {r: free(state["inventory"][c["centre_id"]][r]) for r in PLAN_RESOURCES}} for c in state["centres"]}
        s = self._call(self.opt.build_snapshot, horizon=horizon, demand_mode=demand_mode, demand_source="forecast", inventory=inv, forecasts=forecasts, scenario_id=scenario_id)
        req_zone: dict = {}
        for d in s.destinations:
            if d.kind == "shelter":
                for r in PLAN_RESOURCES:
                    req_zone[d.zone_id, r] = req_zone.get((d.zone_id, r), 0) + state["requested"].get((d.destination_id, r), 0)
        for d in s.destinations:
            for r in PLAN_RESOURCES:
                way = state["committed"].get((d.destination_id, r), 0)
                if d.kind == "shelter":
                    out = state["outstanding"].get((d.destination_id, r), 0)
                    d.verified_request[r] = out
                    d.need[r] = 0 if demand_source == "forecast_only" else max(0, out - way)
                elif demand_source == "requests_only":
                    d.need[r] = 0
                else:
                    other = 0 if demand_source == "forecast_only" else req_zone.get((d.zone_id, r), 0)
                    d.need[r] = max(0, d.need[r] - other - way)
        vols = {v["volunteer_id"]: v["status"] for v in state["volunteers"]}
        for v in s.volunteers:
            st = vols.get(v.volunteer_id, "inactive")
            v.status = "assigned" if v.volunteer_id in state["busy"] else st if st in ("available", "assigned", "inactive") else "cancelled"
        for b in s.shelter_beds:
            x = next((q for q in state["shelters"] if q["shelter_id"] == b.shelter_id), None)
            if x:
                b.capacity, b.occupied = int(x["capacity_beds"]), int(x["current_occupancy"])
        s.warnings = [w for w in s.warnings if "verified shelter requests" not in w and "already assigned" not in w]
        s.provenance = {**s.provenance, "demand_source": demand_source, "stock_source": "operational datastore (synthetic seed)"}
        return s.seal()

    def optimise(self, snapshot, strategy: str):
        return self._call(self.opt.optimize, strategy=strategy, snapshot=snapshot)

    def baseline(self, name: str, snapshot) -> dict:
        return self._call(self.opt.run_baseline, name, snapshot).metrics

    def before(self, state: dict, horizon: int, forecasts) -> dict:
        rows = self.shortages(state, horizon, None, forecasts)["shortages"]
        return {(x["zone_id"], x["resource"]): x["coverage_pct"] / 100 for x in rows if x["resource"] in PLAN_RESOURCES}

    def layers(self, plan, before: dict | None) -> dict:
        return self._call(self.opt.export_geojson, plan, None, before or {("", ""): 0.0})

    def details(self, plan) -> list[dict]:
        return self._call(self.opt.get_assignment_details, plan)

    def reoptimise(self, plan, event: dict, **operational):
        with self._lock:
            self.opt.plans[plan.plan_id] = plan
            new = self._call(self.opt.reoptimize, plan, event, **operational)
            return new, self.opt.change_summary(new)

    @staticmethod
    def dump(plan) -> dict:
        d = plan.to_dict(include_snapshot=True)
        d["crews"] = [dataclasses.asdict(c) for c in plan.crews]
        return d

    @staticmethod
    def restore(d: dict):
        from optimization.planning import Plan
        from optimization.routing.volunteer_assignment import Crew
        from optimization.schemas import PlanningSnapshot
        return Plan(snapshot=PlanningSnapshot.model_validate(d["snapshot"]), strategy=d["strategy"], assignments=d["assignments"], routes=d["routes"],
                    unrouted=d["unrouted"], crews=[Crew(**{**c, "shift": tuple(c["shift"])}) for c in d["crews"]], beds=d["shelter_bed_placement"], solver=d["solver"],
                    version=d["version"], parent_plan_id=d["parent_plan_id"], plan_id=d["plan_id"], metrics=d["metrics"], notes=d["notes"])
