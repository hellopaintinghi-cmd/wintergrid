"""Baseline allocators. Same supply, need, storage and reachability limits as the optimiser; same router afterwards."""
from __future__ import annotations

import numpy as np

from .constraints import AllocationProblem


def _room(p: AllocationProblem, sol: np.ndarray, d: int) -> float:
    return p.storage[d] - (p.base[d] + sol[:, d].sum(0)) @ p.load


def nearest_fill(p: AllocationProblem, order, target: np.ndarray | None = None, single_centre: bool = False) -> np.ndarray:
    """Serve destinations in `order`, each from its nearest (road) centre with stock, then the next nearest, ..."""
    sol = np.zeros((len(p.centres), len(p.dests), p.need.shape[1]), dtype=int)
    left, goal = p.supply.copy(), p.need if target is None else target
    for d in order:
        cs = [c for c in np.argsort(p.km[:, d], kind="stable") if p.eligible[c, d]]
        for r in range(goal.shape[1]):
            rem = goal[d, r]
            for c in (cs[:1] if single_centre else cs):
                q = int(min(rem, left[c, r], max(0.0, _room(p, sol, d)) / p.load[r]))
                if q > 0:
                    sol[c, d, r] += q
                    left[c, r] -= q
                    rem -= q
                if rem <= 0:
                    break
    return sol


def fcfs(p: AllocationProblem, seed: int = 42) -> np.ndarray:
    """A. Request order (synthetic: a fixed seeded permutation, since no request timestamps exist)."""
    return nearest_fill(p, np.random.default_rng(seed).permutation(len(p.dests)))


def nearest_centre(p: AllocationProblem) -> np.ndarray:
    """B. Every destination uses only its closest feasible centre; closest pairs are served first."""
    near = np.where(p.eligible, p.km, np.inf).min(0)
    return nearest_fill(p, np.argsort(near, kind="stable"), single_centre=True)


def proportional(p: AllocationProblem) -> np.ndarray:
    """C. Every destination gets the same share of its need, min(1, supply / demand) per resource."""
    f = np.minimum(1.0, p.supply.sum(0) / np.maximum(p.need.sum(0), 1))
    near = np.where(p.eligible, p.km, np.inf).min(0)
    return nearest_fill(p, np.argsort(near, kind="stable"), np.floor(p.need * f))


def greedy_vulnerability(p: AllocationProblem) -> np.ndarray:
    """D. Highest WVI first."""
    return nearest_fill(p, np.argsort(-p.wvi, kind="stable"))


BASELINES = {"fcfs": fcfs, "nearest_centre": nearest_centre, "proportional": proportional,
             "greedy_vulnerability": greedy_vulnerability}


def service_rank(p: AllocationProblem, method: str, seed: int = 42) -> np.ndarray:
    """Order in which a baseline would dispatch destinations (0 = first). Ties mean no preference."""
    n = len(p.dests)
    if method == "fcfs":
        return np.argsort(np.random.default_rng(seed).permutation(n))
    if method == "greedy_vulnerability":
        return np.argsort(np.argsort(-p.wvi, kind="stable"))
    return np.zeros(n, dtype=int)
