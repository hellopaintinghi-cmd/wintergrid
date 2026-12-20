"""Lexicographic mixed-integer allocation (OR-Tools / SCIP).

Variables   x[c,d,r] ∈ Z≥0 items sent; y[d,r,k] ≥ 0 coverage segment k; t[r] ∈ [0,1] minimum zone coverage.
Constraints Σ_d x ≤ supply[c,r];  Σ_c x = Σ_k y ≤ need[d,r];  Σ_r load·already+x ≤ storage[d];
            Σ load·cycle·x ≤ fleet capacity-minutes;  Σ_{d∈z} (x + already) ≥ t[r]·need[z,r].
Stages      (1) maximise Σ_r t[r] (equity_first: fully; balanced: up to coverage_floor, just above critical)
            (2) maximise Σ priority·segment weight·y, keeping stage 1
            (3) minimise Σ load·km·x, keeping stages 1 and 2.
            (4) with every destination's totals now fixed, re-solve "which centre serves whom" exactly per resource
                as a min-cost flow. Coverage cannot change; it repairs stage 3 when that stops at its node limit.
"""
from __future__ import annotations

import time

import numpy as np
from ortools.linear_solver import pywraplp

from ..common import RESOURCES
from .constraints import AllocationProblem
from .objectives import priority_weights, segment_spec

STATUS = {pywraplp.Solver.OPTIMAL: "optimal", pywraplp.Solver.FEASIBLE: "feasible_limit_reached",
          pywraplp.Solver.INFEASIBLE: "infeasible", pywraplp.Solver.NOT_SOLVED: "not_solved"}


def reassign_lanes(p: AllocationProblem, sol: np.ndarray, cfg: dict) -> np.ndarray:
    """Cheapest lanes for the given destination totals (exact, integral). Keeps `sol` if it would break fleet capacity."""
    from ortools.graph.python import min_cost_flow
    C, D, R = sol.shape
    new = np.zeros_like(sol)
    for r in range(R):
        tot = sol[:, :, r].sum(0)
        if tot.sum() == 0:
            continue
        f, arcs = min_cost_flow.SimpleMinCostFlow(), {}
        for c in range(C):
            f.add_arc_with_capacity_and_unit_cost(C + D, c, int(p.supply[c, r]), 0)
            for d in range(D):
                if tot[d] and p.eligible[c, d]:
                    arcs[f.add_arc_with_capacity_and_unit_cost(c, C + d, int(tot[d]), int(round(p.km[c, d] * 1000)))] = (c, d)
        for d in range(D):
            f.set_node_supply(C + d, -int(tot[d]))
        f.set_node_supply(C + D, int(tot.sum()))
        if f.solve() != f.OPTIMAL:
            return sol
        for a, (c, d) in arcs.items():
            new[c, d, r] = f.flow(a)
    effort = lambda x: float((x @ p.load * np.where(x.any(2), p.km, 0)).sum())  # noqa: E731
    minutes = float((new @ p.load * np.where(new.any(2), p.cycle_minutes(cfg), 0)).sum())
    return new if effort(new) <= effort(sol) and minutes <= p.fleet_capacity_minutes + 1e-6 else sol


def solve_allocation(p: AllocationProblem, strategy: str, cfg: dict, time_limit_s: float | None = None) -> dict:
    if strategy not in cfg["strategies"]:
        raise ValueError(f"unknown strategy {strategy!r}; choose from {list(cfg['strategies'])}")
    st, t0 = cfg["strategies"][strategy], time.perf_counter()
    limit = cfg["solver"]["mip_time_limit_s"] if time_limit_s is None else time_limit_s
    C, D, R = len(p.centres), len(p.dests), len(RESOURCES)
    w, (widths, sw) = priority_weights(p, st), segment_spec(st, cfg)
    s = pywraplp.Solver.CreateSolver("SCIP")
    prm = pywraplp.MPSolverParameters()
    s.SetSolverSpecificParametersAsString(f"limits/totalnodes = {cfg['solver']['mip_node_limit']}")   # deterministic stop
    x = {(c, d, r): s.IntVar(0, float(min(p.supply[c, r], p.need[d, r])), f"x_{c}_{d}_{r}")
         for c in range(C) for d in range(D) for r in range(R)
         if p.eligible[c, d] and p.need[d, r] > 0 and p.supply[c, r] > 0}
    inc = {(d, r): [x[c, d, r] for c in range(C) if (c, d, r) in x] for d in range(D) for r in range(R)}
    out = {(c, r): [x[c, d, r] for d in range(D) if (c, d, r) in x] for c in range(C) for r in range(R)}
    for (c, r), vs in out.items():
        if vs:
            s.Add(s.Sum(vs) <= float(p.supply[c, r]))
    gain = []
    # Segments are positions on the coverage curve, so units already served use up the first segments.
    for (d, r), vs in inc.items():
        if not vs:
            continue
        total = p.need[d, r] + p.base[d, r]
        served, ys, pos = p.base[d, r], [], 0.0
        for k, wd in enumerate(widths):
            lo, hi = pos * total, (pos + wd) * total
            pos += wd
            room = max(0.0, hi - max(lo, served))
            y = s.NumVar(0, room, f"y_{d}_{r}_{k}")
            ys.append(y)
            gain.append((w[d, r] * sw[k], y))
        s.Add(s.Sum(vs) == s.Sum(ys))
        s.Add(s.Sum(vs) <= float(p.need[d, r]))
    for d in range(D):
        vs = [p.load[r] * v for r in range(R) for v in inc[d, r]]
        if vs:
            s.Add(s.Sum(vs) <= max(0.0, float(p.storage[d] - p.base[d] @ p.load)))
    if np.isfinite(p.fleet_capacity_minutes) and x:
        cyc = p.cycle_minutes(cfg)
        s.Add(s.Sum([float(p.load[r] * cyc[c, d]) * v for (c, d, r), v in x.items()]) <= float(p.fleet_capacity_minutes))
    stages = []

    def run(name: str, expr, maximise: bool) -> float | None:
        gap = cfg["solver"]["mip_distance_gap" if name == "transport_effort" else "mip_relative_gap"]
        prm.SetDoubleParam(prm.RELATIVE_MIP_GAP, gap)
        s.SetTimeLimit(max(1, int(1000 * limit)))                     # 0 would mean 'no limit' to OR-Tools
        (s.Maximize if maximise else s.Minimize)(expr)
        t = time.perf_counter()
        code = s.Solve(prm)
        ok = code in (pywraplp.Solver.OPTIMAL, pywraplp.Solver.FEASIBLE)
        stages.append({"stage": name, "status": STATUS.get(code, "error"), "objective": float(s.Objective().Value()) if ok else None,
                       "bound": float(s.Objective().BestBound()) if ok else None, "seconds": round(time.perf_counter() - t, 3)})
        return float(s.Objective().Value()) if ok else None

    sol = np.zeros((C, D, R), dtype=int)

    def grab():
        for k, v in x.items():
            sol[k] = int(round(v.solution_value()))

    ok = bool(x)
    if ok and st["min_coverage_stage"] != "none":
        cap = 1.0 if st["min_coverage_stage"] == "full" else cfg["coverage_floor"]
        ts = []
        for r in range(R):
            t = s.NumVar(0, cap, f"t_{r}")
            for z in sorted(set(p.zone_of)):
                ds = [d for d in range(D) if p.zone_of[d] == z]
                tot = sum(p.need[d, r] + p.base[d, r] for d in ds)
                vs = [v for d in ds for v in inc[d, r]]
                if tot > 0 and (vs or any(p.base[d, r] > 0 for d in ds)):      # unreachable zones are reported, not binding
                    s.Add(s.Sum(vs) + float(sum(p.base[d, r] for d in ds)) >= t * float(tot))
            ts.append(t)
        best = run("min_zone_coverage", s.Sum(ts), True)
        ok = best is not None
        if ok:
            grab()
            s.Add(s.Sum(ts) >= best - 0.005)
    if ok:
        best = run("priority_coverage", s.Sum([a * y for a, y in gain]), True)
        if best is not None:
            grab()
            s.Add(s.Sum([a * y for a, y in gain]) >= best * (1 - cfg["coverage_loss_tolerance"]))
            if run("transport_effort", s.Sum([float(p.load[r] * p.km[c, d]) * v for (c, d, r), v in x.items()]), False) is not None:
                grab()
            t = time.perf_counter()
            sol = reassign_lanes(p, sol, cfg)
            stages.append({"stage": "lane_reassignment", "status": "optimal", "objective": float((sol @ p.load * np.where(sol.any(2), p.km, 0)).sum()),
                           "bound": None, "seconds": round(time.perf_counter() - t, 3)})
        else:
            ok = sol.any()
    if not x:
        status = "optimal" if (p.need.sum() == 0 or p.supply.sum() == 0) else "infeasible"
    elif not ok:
        status = "fallback_greedy"
        from .baselines import nearest_fill
        sol = nearest_fill(p, np.argsort(-w.max(1), kind="stable"))
    else:
        status = "optimal" if all(a["status"] == "optimal" for a in stages) else "feasible_limit_reached"
        if status != "optimal":
            from .baselines import nearest_fill
            alt = nearest_fill(p, np.argsort(-w.max(1), kind="stable"))
            if sol.sum() == 0 and alt.sum() > 0:           # stopped at the trivial empty solution; routing enforces the fleet limit
                sol, status = alt, "fallback_greedy"
    return {"x": sol, "status": status, "stages": stages, "seconds": round(time.perf_counter() - t0, 3), "weights": w,
            "gap_tolerance": cfg["solver"]["mip_distance_gap"]}


def place_shelter_beds(zones: list[tuple[str, int]], shelters: list[tuple[str, int]], km: np.ndarray, max_km: float) -> dict:
    """Integer placement of people needing a bed: maximise people placed, then minimise distance (min-cost flow)."""
    from ortools.graph.python import min_cost_flow
    f = min_cost_flow.SimpleMinCostFlow()
    Z, S = len(zones), len(shelters)
    src, snk, unm = Z + S, Z + S + 1, Z + S + 2
    total, big, arcs = int(sum(n for _, n in zones)), 10_000_000, {}
    for i, (_, n) in enumerate(zones):
        f.add_arc_with_capacity_and_unit_cost(src, i, int(n), 0)
        f.add_arc_with_capacity_and_unit_cost(i, unm, int(n), big)
        for j in range(S):
            if np.isfinite(km[i, j]) and km[i, j] <= max_km:
                arcs[f.add_arc_with_capacity_and_unit_cost(i, Z + j, int(n), int(round(km[i, j] * 1000)))] = (i, j)
    for j, (_, cap) in enumerate(shelters):
        f.add_arc_with_capacity_and_unit_cost(Z + j, snk, int(cap), 0)
    f.add_arc_with_capacity_and_unit_cost(unm, snk, total, 0)
    f.set_node_supply(src, total)
    f.set_node_supply(snk, -total)
    code = f.solve()
    if code != f.OPTIMAL:
        return {"status": "infeasible", "placements": [], "needed": total, "placed": 0, "unplaced": total}
    pl = [{"zone_id": zones[i][0], "shelter_id": shelters[j][0], "people": int(f.flow(a)), "road_km": round(float(km[i, j]), 2)}
          for a, (i, j) in arcs.items() if f.flow(a) > 0]
    placed = sum(q["people"] for q in pl)
    return {"status": "optimal", "placements": pl, "needed": total, "placed": placed, "unplaced": total - placed}
