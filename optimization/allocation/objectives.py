"""Priority weights per strategy. Transparent, configurable, and never zero: no zone is excluded."""
from __future__ import annotations

import numpy as np

from .constraints import AllocationProblem


def priority_weights(p: AllocationProblem, st: dict) -> np.ndarray:
    """D × R value of one delivered item = essential weight × (1 + a·vulnerability + b·verified share).

    Vulnerability is the WVI min-max scaled across destinations. Absolute demand enters through the number of
    units, severity of unmet demand through diminishing-returns segments, accessibility through the min-coverage stage.
    """
    rng = np.ptp(p.wvi)
    vul = (p.wvi - p.wvi.min()) / rng if rng > 0 else np.zeros_like(p.wvi)
    ver = np.divide(p.verified, p.need, out=np.zeros_like(p.need), where=p.need > 0)
    return p.essential * (1 + st["vulnerability"] * vul[:, None] + st["verified"] * ver)


def segment_spec(st: dict, cfg: dict) -> tuple[list[float], list[float]]:
    """(segment widths as share of need, weights); one segment when diminishing returns are off."""
    if not st["segments"]:
        return [1.0], [1.0]
    b = [0.0] + cfg["segments"]["breaks"]
    return [y - x for x, y in zip(b, b[1:])], cfg["segments"]["weights"]
