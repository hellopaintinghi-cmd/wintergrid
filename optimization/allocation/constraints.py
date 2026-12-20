"""Allocation problem data: everything the MIP and all baselines share, so comparisons use equal constraints."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from ..common import RESOURCES
from ..routing.distance_matrix import TravelMatrix
from ..schemas import PlanningSnapshot


@dataclass
class AllocationProblem:
    centres: list[str]
    dests: list[str]
    zone_of: list[str]
    supply: np.ndarray            # C × R, available (after reservations and emergency reserve)
    need: np.ndarray              # D × R, outstanding
    verified: np.ndarray          # D × R, part of need backed by a shelter request
    storage: np.ndarray           # D, load units
    km: np.ndarray                # C × D road distance
    minutes: np.ndarray           # C × D
    eligible: np.ndarray          # C × D bool
    load: np.ndarray              # R, load units per item
    essential: np.ndarray         # R
    wvi: np.ndarray               # D (zone WVI, 0-100)
    fleet_capacity_minutes: float = np.inf
    already: np.ndarray | None = None      # D × R already delivered / in transit / kept (replanning)
    notes: list[str] = field(default_factory=list)

    @property
    def base(self) -> np.ndarray:
        return self.already if self.already is not None else np.zeros_like(self.need)

    def cycle_minutes(self, cfg: dict) -> np.ndarray:
        """Approximate vehicle minutes for one out-and-back trip incl. handling (both ends)."""
        v = cfg["volunteers"]
        return 2 * self.minutes + 2 * v["handling_fixed_min"]


def build_problem(s: PlanningSnapshot, m: TravelMatrix, cfg: dict, fleet_capacity_minutes: float = np.inf) -> AllocationProblem:
    C, D = [c.centre_id for c in s.centres], [d.destination_id for d in s.destinations]
    ci, di = [m.pos[c] for c in C], [m.pos[d] for d in D]
    T, K = m.time_min[np.ix_(ci, di)], m.dist_km[np.ix_(ci, di)]
    el = np.isfinite(T) & (T <= cfg["roads"]["max_leg_minutes"])
    wvi = {z.zone_id: z.wvi for z in s.zones}
    need = np.array([[d.need.get(r, 0) for r in RESOURCES] for d in s.destinations], dtype=float).reshape(len(D), 3)
    ver = np.array([[min(d.need.get(r, 0), d.verified_request.get(r, 0)) for r in RESOURCES] for d in s.destinations], dtype=float).reshape(len(D), 3)
    p = AllocationProblem(C, D, [d.zone_id for d in s.destinations],
                          np.array([[c.available(r) for r in RESOURCES] for c in s.centres], dtype=float).reshape(len(C), 3),
                          need, ver, np.array([d.storage_units for d in s.destinations], dtype=float), K, T, el,
                          np.array([cfg["load_units"][r] for r in RESOURCES], dtype=float),
                          np.array([cfg["essential_weights"][r] for r in RESOURCES], dtype=float),
                          np.array([wvi[d.zone_id] for d in s.destinations], dtype=float), fleet_capacity_minutes)
    for j, d in enumerate(D):
        if not el[:, j].any():
            p.notes.append(f"{d}: no donation centre reachable by road within {cfg['roads']['max_leg_minutes']} min; its demand cannot be routed")
    return p
