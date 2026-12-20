# WinterGrid — Part 2 Report: Vulnerability Intelligence & Explainable Risk Engine

**Scoring version:** `wvi-1.0.0+<config hash>` (see `ml/models/vulnerability/feature_schema.json`) · **Seed:** 42
**Runtime:** the full Part 2 pipeline takes about 26 s on a MacBook CPU (training and surrogate stage about 17 s). No GPU or TPU is needed.

> All numbers below come from partly synthetic demonstration data. They describe the behaviour of the scoring system, not real humanitarian need in Prayagraj.

## 1. Selected operational approach
**The transparent composite Winter Vulnerability Index (WVI) is the operational scorer.**
1. **No independent target.** There is no observed vulnerability label. The four demand targets are outputs of the synthetic Part 1 generator and belong to Part 3, so they are not used as ground truth.
2. **Surrogates add nothing operationally.** ML surrogates can only reproduce the formula. They do so closely on unseen dates, but lose fidelity on unseen zones (§5). They add approximation error and hide the logic.
3. **The composite has the properties a humanitarian tool needs.** It is exact and additive (contributions sum to the score), monotone in every adverse input (verified), re-weightable, overridable by humans, and auditable. It scores 30 zones in about 8 ms.

## 2. Framework, features and weights
WVI = 100 · Σ_d W_d · D_d, where D_d = Σ_f w̃_f · n_f. Here n_f ∈ [0, 1] is the oriented, normalised feature, and w̃_f are the internal weights renormalised over the features present.

| Dimension (weight) | Indicators (internal weight, direction) | Provenance |
|---|---|---|
| **Environmental exposure (0.35)** | min temp t−1 (0.20, −), apparent mean temp t−1 (0.20, −), 7-day rolling min (0.15, −), Tmin anomaly (0.10, −), consecutive cold days (0.15, +, log), cold days in last 7 (0.10, +), max wind (0.07, +), humidity (0.03, +). Cold-wave severity is reported with weight 0 because it is collinear with Tmin. | real (ERA5) |
| **Social susceptibility (0.30)** | homeless ratio (0.30), elderly ratio (0.20), low-income household ratio (0.20), outdoor-worker ratio (0.15), population density (0.15, log). *Child ratio: no data, excluded.* | synthetic / estimated |
| **Infrastructure accessibility (0.20)** | distance to nearest shelter (0.30, +), shelter beds per 100 priority residents within 5 km (0.30, −), distance to donation centre (0.20, +), road density (0.20, −). *Healthcare access: no data, excluded.* | derived from synthetic; road density from real OSM |
| **Resource scarcity (0.15)** | blankets per priority resident within 5 km (0.25, −), free shelter beds per 100 homeless (0.20, −), lagged shelter pressure (0.20, +), active volunteers per 1,000 priority residents (0.15, −), lagged blanket demand ÷ stock (0.20, +) | derived from synthetic |

**Priority residents** means homeless plus elderly. The dimension weights are **provisional demonstration weights**, not validated policy.

**Separation of concepts.**
* Structural social vulnerability (social) is kept apart from hazard (environmental).
* Structural access (infrastructure: fixed capacity and distance) is kept apart from operational shortage (scarcity: free beds, stock, volunteers, recent pressure).

**Double counting.** Training-set Spearman |ρ| ≥ 0.8 pairs:
* Tmin vs apparent temp (0.95)
* Tmin vs 7-day roll (0.81)
* 7-day roll vs cold days (−0.89)
* population density vs road density (0.97)
* shelter beds per priority resident vs free beds (0.96)

The within-dimension pairs share a fixed dimension budget, so correlated indicators re-distribute weight rather than inflate the total. The density/road pair crosses dimensions on purpose: crowding is a social factor, and road access is an infrastructure factor with the opposite direction. The beds pair separates structural capacity from current availability. The largest cross-dimension correlation of dimension scores is 0.39 (social vs scarcity).

**Normalisation.**
* Winsorised min–max at the 2nd/98th percentiles of **training rows only** (2019-11-08 → 2024-02-17), with optional log1p, oriented so that 1 = more vulnerable.
* Values outside the training range are clipped. This handles extreme values, and it also means the score saturates under unprecedented cold.

**Missing data.** Weights are renormalised within the dimension. If a whole dimension is missing, the training median is used and flagged. Missing inputs are listed in each response.

**Risk bands** (relative planning categories, **not** official or clinical thresholds): Low 0–24, Moderate 25–49, High 50–74, Critical 75–100.

**Human override.** `score_zone(..., override={"score"|"category", "reason", "by"})` keeps the computed values alongside the override. A reason is mandatory.

## 3. Score distribution
| | mean | 5th pct | median | 95th pct | moderate / high share |
|---|---|---|---|---|---|
| train | 42.9 | 29.1 | 42.0 | 59.4 | 77% / 22% |
| validation | 40.4 | 27.4 | 39.7 | 54.9 | 85% / 13% |
| test | 42.9 | 31.1 | 41.5 | 58.5 | 79% / 21% |

**Normal-winter snapshot** (training-median weather): mean 41.3, range 34.1–55.5. 29 zones are moderate and 1 is high.

**Highest priority (normal winter):**

| rank | zone | WVI | sensitivity range | rank range | share of draws in top 5 |
|---|---|---|---|---|---|
| 1 | Z01 (grid R1C1) | 55.5 high | 46.9–64.6 | 1–7 | 0.92 |
| 2 | Z13 (near Chakia) | 49.7 | 40.5–57.5 | 1–15 | 0.61 |
| 3 | Z06 (grid R1C6) | 49.3 | 43.3–56.4 | 1–13 | 0.69 |
| 4 | Z07 (near Cantonment) | 48.7 | 41.3–57.1 | 1–15 | 0.61 |
| 5 | Z18 (grid R3C6) | 48.3 | 39.3–55.2 | 2–17 | 0.46 |

The top 5 is driven by sparse shelter and road access (Z01, Z06, Z07) and by high homeless and low-income shares (Z13). Because WVI measures **intensity**, a sparse peripheral zone (Z01, about 7.5 k people) can outrank dense zones. `zone_scores.csv` therefore also carries `population` and `priority_population` for magnitude-aware allocation in Part 4.

## 4. Baseline comparison: configured weights vs equal weights
* Row-level Spearman 0.93; category agreement 88.6%; mean |Δ| 3.1 points.
* Per-date zone ranking: Spearman 0.945 (minimum 0.932) and **top-5 Jaccard 1.00 on every date in every split**.
* The top-priority set is robust to this choice of weighting. Mid-table order is not.

## 5. ML experiments
**Unsupervised profiling** uses the 30 zones and 13 normalised zone-varying indicators. Environmental features are excluded because they are identical across zones.

| method | best k | silhouette | Davies-Bouldin | bootstrap ARI |
|---|---|---|---|---|
| K-Means | 2 | 0.251 | 1.48 | **0.86** |
| Ward | 2 | 0.225 | 1.50 | 0.61 |
| GMM (diag) | 2 | 0.251 | 1.48 | 0.65 |

Selected: K-Means, k = 2 (highest silhouette among stable solutions without singleton clusters). The structure is weak (silhouette ≈ 0.25, n = 30), so the profiles are exploratory:
* **Profile 0:** dense, higher homeless share, better road access (social 56, infrastructure 26).
* **Profile 1:** sparser, poorer access (social 49, infrastructure 50).

Profile IDs carry **no risk ordering**.

**Surrogate fidelity.** Hyper-parameters were selected on validation; the final fit used train+validation; the test set was scored once. Zone holdout used 5-fold GroupKFold over zones in the training period.

| model | test MAE | test R² | test Spearman | test category agreement | zone-holdout MAE | zone-holdout R² |
|---|---|---|---|---|---|---|
| Ridge | 0.70 | 0.988 | 0.995 | 97.6% | **1.71** | 0.75 |
| Random Forest | 0.59 | 0.992 | 0.996 | 98.8% | 3.76 | 0.72 |
| HistGradientBoosting | 0.41 | 0.996 | 0.998 | 98.8% | 3.46 | 0.76 |
| XGBoost | **0.34** | **0.997** | 0.999 | 99.1% | 3.22 | 0.78 |

**These metrics measure only how well a model imitates the formula.** On unseen zones every model loses substantial fidelity. Trees cannot extrapolate to unseen zone profiles. The formula needs no fitting, so none of these surrogates is deployed and no model file is saved. Permutation importance of the XGBoost surrogate ranks Tmin, shelter beds per priority resident and apparent temperature highest, consistent with the formula's weights. SHAP was not added: the composite already gives exact additive attributions.

## 6. Explainability
Each zone response contains:
* the overall score, category and four dimension scores
* each dimension's point contribution (these sum to the score)
* the top factors, ranked by **excess contribution over a typical zone-day** (training-median normalised value)
* the full per-feature contribution table (`explain_zone`)
* the data-provenance share (60–75% synthetic/estimated for most zones)
* reliability warnings and a templated explanation that uses only computed numbers

The notebook shows stacked contribution bars, per-feature contribution bars, radar charts, distributions, maps and surrogate importance.

## 7. Sensitivity and uncertainty
**Weight sensitivity.** 2,000 Dirichlet draws (concentration 40) gave a mean Spearman vs base of 0.96 (5th percentile 0.90) and a mean top-5 Jaccard of 0.96. One-at-a-time ±10 pp shifts give Spearman ≥ 0.94 with top-5 unchanged. Environmental weight shifts never change the order, because exposure is city-wide.

**Monte Carlo** (1,000 draws) perturbed:
* demographic counts: population ±15%, homeless ±40%, elderly ±15%, low-income ±20%, outdoor workers ±25%
* per-site shelter capacity ±15% and blanket stock ±25%
* volunteer availability ±25%
* dimension weights

Results:
* Mean 5–95% range width: 15.0 points (inputs alone 13.6; weights alone 5.9). Synthetic demographics dominate the uncertainty.
* **Only Z01 holds a stable rank** (range 1–7). The other 29 zones move ≥ 8 places, because scores are tightly packed (34–50).
* Ten zones could change category within their range.

These are **scenario-based sensitivity ranges, not calibrated confidence intervals**.

## 8. Spatial findings
* Queen contiguity on the 6 × 5 grid. Global Moran's I = 0.016, permutation p = 0.25: **no significant spatial clustering**, and no LISA hotspots at p < 0.05.
* Potentially underserved clusters (above-median social need and a top-third access gap): **{Z01, Z07, Z08, Z13}** (western and north-western edge) and {Z18}.
* `vulnerability_map.geojson` (normal winter) and `vulnerability_map_scenarios.geojson` (30 zones × 5 scenarios) are in EPSG:4326, use the unchanged Part 1 geometries, and carry `official_boundary = 0`.

## 9. Cold-wave scenarios (all hypothetical)
| scenario | mean WVI | range | zones changing band | high + critical |
|---|---|---|---|---|
| Normal winter | 41.3 | 34.1–55.5 | — | 1 |
| Moderate cold wave (−4 °C, +4 km/h, 3 days) | 53.1 | 45.9–67.3 | 17 | 18 |
| Severe cold wave (−7 °C, +8 km/h, 6 days) | 60.6 | 53.4–74.8 | 29 | 30 |
| Severe + shortages (−30% beds, +25% occupancy, −50% blankets, −40% volunteers) | 62.9 | 55.6–76.1 | 30 | 30 (Z01 critical) |
| Severe + relief surge (+30% beds, +5,000 blankets, +30% volunteers) | 59.6 | 52.8–74.2 | 29 | 30 |

* Zone rankings stay stable across scenarios (Spearman ≥ 0.98 vs baseline, top-5 unchanged).
* A temperature sweep (0 to −12 °C) is monotone non-decreasing. It saturates below about −8 to −10 °C because of winsorisation.
* Resource shortages add about 2.4 points and relief removes about 1.0, reflecting the 15% scarcity weight. Part 4 can raise that weight in its config.
* **Feature propagation:**
  * Temperature shifts Tmin, mean/max, apparent temperature and the anomaly.
  * Duration scales the 7-day rolling mean and sets the consecutive-cold-day count.
  * Wind changes apparent temperature by −0.194 °C per km/h (Steadman).
  * Capacity, occupancy, stock and volunteer factors recompute every ratio-based feature.
  * Humidity and the climatology are held fixed (documented).

## 10. Integration guide (Parts 3–5)
```python
from ml.vulnerability import VulnerabilityEngine
engine = VulnerabilityEngine.load()                        # loads artifacts; never retrains
engine.score_zone("Z09", "2026-01-10")                     # historical date (winter days in master)
engine.score_all_zones("normal_winter")
engine.explain_zone("Z09", "2026-01-10")                   # full contribution table + rank
engine.rank_zones("2026-01-10")
engine.simulate_scenario({"id": "cw", "temperature_delta_c": -6, "duration_days": 4, "blanket_inventory_factor": 0.6})
engine.score_snapshot({"temp_min_c_lag1": 4.5, "apparent_temp_mean_c_lag1": 7.0}, label="2026-12-28")  # forecast date
engine.export_geojson("normal_winter")                     # FeatureCollection for MapLibre
engine.score_batch([{"zone_id": "Z01", "date": "normal_winter"}])
```
* All responses are JSON-serialisable and carry `meta.model_version`, `scoring_method`, `data_status`, the weights, bands and a disclaimer.
* Bad zone IDs and date formats raise `ValueError`. Dates without history raise `KeyError`, pointing to `score_snapshot`.
* FastAPI or Lambda can wrap these methods directly. They need no AWS credentials and no frontend dependencies. Latency: `score_all_zones` 8 ms, `score_zone` 6 ms, `simulate_scenario` 15 ms (median).
* **Part 3** can use WVI dimension scores as lagged covariates for demand forecasting (computed only from t−1 inputs). **Part 4** should weight allocation by WVI × `priority_population`.

## 11. Limitations
1. Synthetic or estimated inputs supply most of each score (60–75% for most zones), and rankings below the top 1–5 are not robust to the assumption ranges.
2. There is one weather grid point, so environmental exposure is city-wide.
3. Child population and healthcare access are not yet available. They are excluded and reported. Healthcare could come from OSM `amenity=hospital|clinic` once Overpass is reachable.
4. Scenario weather propagation is approximate (single-series lags).
5. Normalisation saturates beyond the training 98th percentile.
6. Spatial statistics on a 30-cell grid have low power.
7. The weights and bands are not validated.

## 12. Ethical considerations
* WVI is decision support. It must never be used to deny, delay or ration aid to individuals, and every output says so.
* Final distribution decisions stay with human coordinators. Overrides are recorded with a reason and the original computed values.
* Labels describe zones, never people. Before any real deployment, the data must be replaced with agency or community data and the weights reviewed with local stakeholders.
