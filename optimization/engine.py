"""OptimizationEngine: reusable, backend-independent planning interface. No credentials, network or retraining.

    engine = OptimizationEngine.load()
    plan = engine.optimize(horizon=72, strategy="balanced", demand_mode="expected")
    engine.compare_baselines(plan.snapshot)
    engine.get_assignment_details(plan.plan_id)
    new_plan = engine.reoptimize(plan, {"type": "volunteer_cancelled", "volunteer_id": "V009", "at": "D1 12:00"})
    engine.export_geojson(plan)

Every plan is a PROPOSAL for human review. Nothing here reserves stock or dispatches volunteers.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from ml.preprocessing.common import PROJECT_ROOT

from . import evaluation as EV
from . import spatial as SP
from .allocation.baselines import BASELINES
from .common import RESOURCES, load_ocfg
from .explainability import explain_assignment, explain_unmet
from .planning import Plan, make_plan, verify_plan
from .routing.distance_matrix import TravelMatrix, get_matrix
from .routing.road_graph import RoadGraph
from .routing.shortest_path import UnreachableError, shortest_path
from .schemas import PlanningSnapshot, ReallocationEvent
from .simulation.reallocation import parse_clock, reoptimize
from .snapshot import SnapshotBuilder, matrix_points


class PlanInfeasibleError(RuntimeError):
    """A plan failed independent verification. It is never returned as executable."""


class OptimizationEngine:
    def __init__(self, cfg: dict, graph: RoadGraph, forecast_engine=None, matrix_cache: Path | None = None):
        self.cfg, self.graph, self.fe, self.cache = cfg, graph, forecast_engine, matrix_cache
        self.builder = SnapshotBuilder(cfg, forecast_engine, graph) if forecast_engine else None
        self._graphs, self._matrices, self.plans, self.changes = {(): graph}, {}, {}, {}

    @classmethod
    def load(cls, config_path: str | None = None) -> "OptimizationEngine":
        from ml.forecasting import ForecastEngine
        cfg = load_ocfg(config_path)
        adir = PROJECT_ROOT / cfg["paths"]["artifacts"]
        gp = adir / "road_graph.npz"
        if gp.exists():
            g = RoadGraph.load(gp)
        else:
            g = RoadGraph.build(cfg)
        return cls(cfg, g, ForecastEngine.load(), adir / "travel_matrix.npz")

    # ------------------------------------------------------------------ roads
    def graph_for(self, s: PlanningSnapshot) -> RoadGraph:
        k = tuple(s.closed_ways)
        if k not in self._graphs:
            self._graphs[k] = self.graph.without(k)
        return self._graphs[k]

    def matrix(self, s: PlanningSnapshot) -> TravelMatrix:
        pts = matrix_points(s)
        k = (tuple(s.closed_ways), tuple((p["id"], p["latitude"], p["longitude"]) for p in pts))
        if k not in self._matrices:
            self._matrices[k] = get_matrix(self.graph_for(s), pts, self.cfg, None if s.closed_ways else self.cache)
        return self._matrices[k]

    def route_between(self, s: PlanningSnapshot, a: str, b: str) -> dict:
        m = self.matrix(s)
        if not np.isfinite(m.minutes(a, b)):
            raise UnreachableError(f"no road route from {a} to {b}")
        return shortest_path(self.graph_for(s), int(m.node[m.pos[a]]), int(m.node[m.pos[b]]))

    # ------------------------------------------------------------------ planning
    def build_snapshot(self, **kw) -> PlanningSnapshot:
        if self.builder is None:
            raise RuntimeError("no forecast engine loaded; pass a complete PlanningSnapshot instead")
        return self.builder.build(**kw)

    def _finish(self, plan: Plan, now: float = 0.0) -> Plan:
        bad = verify_plan(plan, self.matrix(plan.snapshot), self.cfg, now)
        if bad:
            raise PlanInfeasibleError("; ".join(bad[:8]))
        plan.metrics = EV.plan_metrics(plan, self.cfg) | {"verified_feasible": True}
        if plan.metrics["total_unmet"] > 0:
            plan.notes.append(f"{plan.metrics['total_unmet']:.0f} items of planned demand remain unmet; this is a partial plan")
        cov = EV.zone_coverage(plan.snapshot, plan.delivered(), self.cfg)
        zero = sorted(set(cov[(cov.need > 0) & (cov.delivered == 0)].zone_id))
        if zero:
            plan.notes.append(f"WARNING: this policy leaves {', '.join(zero)} with no delivery of at least one needed resource; "
                              "review before approval or use 'balanced' / 'equity_first'")
        self.plans[plan.plan_id] = plan
        return plan

    def optimize(self, horizon: int = 72, strategy: str = "balanced", demand_mode: str = "expected",
                 snapshot: PlanningSnapshot | dict | None = None, use_emergency_reserve: bool = False,
                 time_limit_s: float | None = None, **snapshot_args) -> Plan:
        if strategy not in self.cfg["strategies"]:
            raise ValueError(f"unknown strategy {strategy!r}; choose from {list(self.cfg['strategies'])}")
        s = self._snap(snapshot) if snapshot is not None else self.build_snapshot(horizon=horizon, demand_mode=demand_mode, **snapshot_args)
        if use_emergency_reserve:
            s = s.model_copy(deep=True)
            for c in s.centres:
                c.emergency_reserve = {}
            s.warnings.append("emergency reserve released for this plan on request")
            s.seal()
        return self._finish(make_plan(s, self.matrix(s), strategy, self.cfg, time_limit_s))

    def _snap(self, s) -> PlanningSnapshot:
        s = s if isinstance(s, PlanningSnapshot) else PlanningSnapshot.model_validate(s)
        return s if s.snapshot_id else s.seal()

    def run_baseline(self, name: str, snapshot: PlanningSnapshot) -> Plan:
        if name not in BASELINES:
            raise ValueError(f"unknown baseline {name!r}; choose from {list(BASELINES)}")
        return self._finish(make_plan(self._snap(snapshot), self.matrix(snapshot), name, self.cfg))

    def compare_baselines(self, snapshot: PlanningSnapshot, strategies: list[str] | None = None) -> dict[str, dict]:
        """Metrics per method on the SAME snapshot, fleet, road matrix, packing and routing limits."""
        out = {b: self.run_baseline(b, snapshot).metrics for b in BASELINES}
        for st in strategies or list(self.cfg["strategies"]):
            out[st] = self.optimize(strategy=st, snapshot=snapshot).metrics
        return out

    def reoptimize(self, plan: Plan | str, event: dict | ReallocationEvent, **operational) -> Plan:
        """`operational`: optional recorded state, see simulation.reallocation.reoptimize."""
        plan = self._plan(plan)
        ev = event if isinstance(event, ReallocationEvent) else ReallocationEvent.model_validate(event)
        m = self.matrix(plan.snapshot)
        new, change = reoptimize(plan, ev, m, self.matrix, self.cfg,
                                 ways_of=lambda a, b: self.route_between(plan.snapshot, a, b)["osm_ways"], **operational)
        self._finish(new, parse_clock(ev.at))
        a, b = plan.metrics, new.metrics
        change |= {"delivered_change": b["total_delivered"] - a["total_delivered"], "unmet_before": a["total_unmet"], "unmet_after": b["total_unmet"],
                   "road_km_change": round(b["road_km"] - a["road_km"], 2), "duty_hours_change": round(b["duty_hours"] - a["duty_hours"], 2),
                   "critical_pairs_before": a["critical_zone_resource_pairs"], "critical_pairs_after": b["critical_zone_resource_pairs"],
                   "beds_unplaced_before": plan.beds["unplaced"], "beds_unplaced_after": new.beds["unplaced"],
                   "replan_seconds": b["runtime_seconds"]}
        self.changes[new.plan_id] = change
        return new

    def change_summary(self, plan: Plan | str) -> dict:
        return self.changes[self._plan(plan).plan_id]

    # ------------------------------------------------------------------ results
    def _plan(self, p: Plan | str) -> Plan:
        if isinstance(p, Plan):
            return p
        if p not in self.plans:
            raise KeyError(f"unknown plan {p!r} in this engine instance")
        return self.plans[p]

    def get_assignment_details(self, plan_id: Plan | str, shipment_id: str | None = None) -> list[dict]:
        p = self._plan(plan_id)
        m = self.matrix(p.snapshot)
        sel = [a for a in p.assignments if shipment_id in (None, a["shipment_id"])]
        if not sel:
            raise KeyError(f"no shipment {shipment_id!r} in {p.plan_id}")
        return [{**a, "explanation": explain_assignment(p, a, m, self.cfg)} for a in sel]

    def explain_unmet(self, plan: Plan | str) -> list[dict]:
        return explain_unmet(self._plan(plan), self.cfg)

    def stress_test(self, plan: Plan | str) -> dict:
        return EV.stress_test(self._plan(plan), self.cfg)

    def coverage_before(self, horizon: int = 72, forecasts=None, inventory_factor: float = 1.0) -> dict[tuple[str, str], float]:
        """Part 3 view: stock split over zones within 5 km, ignoring transport, reserve and opening hours."""
        from ml.forecasting import shortages as SH
        st = self.fe.static.part1
        snap = SH.default_snapshot(st.centres, st.shelters)
        for x in snap["sites"]:
            x["stock"] = {r: q * (inventory_factor if r != "shelter_beds" else 1) for r, q in x["stock"].items()}
        fc = forecasts if forecasts is not None else self.fe._forecast_df(None, (24, 48, 72))[0]
        sh = SH.assess(fc, snap, self.fe.inputs.zones, self.fe.fcfg, [horizon // 24])
        return {(r.zone_id, r.resource): r.coverage_pct / 100 for r in sh.itertuples() if r.resource in RESOURCES}

    def export_geojson(self, plan: Plan | str, out_dir: str | Path | None = None, before: dict | None = None) -> dict[str, dict]:
        p = self._plan(plan)
        m = self.matrix(p.snapshot)
        zones = self.fe.inputs.zones
        before = before if before is not None else self.coverage_before(p.snapshot.horizon_hours)
        layers = {"optimized_coverage": SP.coverage_layer(p, zones, before, self.cfg),
                  "route_network": SP.routes_layer(p, self.graph_for(p.snapshot), m), "facilities": SP.facilities_layer(p, m)}
        if out_dir:
            for k, v in layers.items():
                SP.write(Path(out_dir) / f"{k}.geojson", v)
        return layers
