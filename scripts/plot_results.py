"""Draws docs/diagrams/results_severe_cold.png from the stored optimisation results (Part 4).   python scripts/plot_results.py"""
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
NAMES = {"nearest_centre": "Nearest centre only", "greedy_vulnerability": "Most vulnerable first", "fcfs": "First come, first served", "proportional": "Proportional shares", "balanced": "WinterGrid, balanced"}
m = json.loads((ROOT / "frontend/public/geo/results.json").read_text())["methods"]
fig, ax = plt.subplots(1, 2, figsize=(11, 3.9), sharey=True)
for a, key, title in ((ax[0], "coverage", "Need met in the whole city"), (ax[1], "worst_zone", "Need met in the worst-served zone")):
    v = [100 * m[k][key] for k in NAMES]
    a.barh(list(NAMES.values()), v, height=0.52, color="#2a6fb0")
    for i, x in enumerate(v):
        a.text(x + 1.5, i, f"{x:.0f}%", va="center", fontsize=11, color="#10263b")
    a.set_title(title, loc="left", fontsize=12, color="#10263b", fontweight="bold")
    a.set_xlim(0, 100)
    a.set_xticks([])
    a.tick_params(length=0, labelsize=11, labelcolor="#10263b")
    for s in a.spines.values():
        s.set_visible(False)
    a.axvline(0, color="#8a99a8", lw=1)
fig.text(0.01, 0.015, "Simulation: severe cold wave (−6 °C), 72 hours, synthetic demand and stock. Stock is the limit, so no method can meet everything.", fontsize=9.5, color="#4a6076")
fig.tight_layout(rect=(0, 0.06, 1, 1), w_pad=3)
fig.savefig(ROOT / "docs/diagrams/results_severe_cold.png", dpi=170, facecolor="white")
