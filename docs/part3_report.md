# WinterGrid — Part 3: Resource Demand & Shortage Forecasting

> **Read this first.** Historical demand is **synthetic**: it is generated from real ERA5 weather and estimated
> demographics (see Part 1). Every accuracy and coverage number here measures how well models recover that
> *simulated* process. None of them is evidence of accuracy on real humanitarian demand. Forecasts and shortage
> labels support human coordinators and must never be used to deny assistance.

Model version: `fc-1.0.0+<config hash>` (see `ml/models/forecasting/metadata.json`). Seed 42 throughout.

## 1. Problem formulation

| | |
|---|---|
| Targets | `blankets_demand`, `food_packages_demand`, `warm_clothing_demand` (items/day) and `shelter_beds_demand` (occupied beds on the target night) |
| Units of forecast | zone (30 demo grid zones) × target day |
| Horizons | 24 h, 48 h, 72 h (target = issuance date + 1, 2, 3 days) |
| Issuance | end of day t0, **23:59 IST** |
| Known at issuance | demand and observed weather **≤ t0**, static zone data, a weather **forecast** for t0+1…t0+3 |
| Output per zone × resource × horizon | point, P10, P50, P90, issuance timestamp, target date, unit, resource kind, WVI score, model used, OOD and fallback warnings, model version, provenance |

Resource kinds are kept apart. Blankets and clothing are durable items handed out, food packages are consumables,
and shelter beds are **occupancy**. Over a multi-day window, item demand is **summed** while shelter beds use the
**peak** night. Beds are never summed across days.

## 2. Dataset construction & leakage prevention (`ml/forecasting/dataset.py`, `features.py`)

* The demand panel is indexed by **calendar date** (zones × every day from 2019-01-01 to 2026-03-31, NaN outside winters).
  All lags are calendar offsets from t0, never row positions.
* **Season guard:** a lag or rolling-window day that belongs to a different winter season is set to NaN. Summers
  are never bridged.
* **Split guard:** a sample exists only if the target date is in the **same season and the same Part 1 split** as
  the issuance date. No target crosses a train/validation/test boundary.
* **History guard:** an issuance date needs at least 14 days of same-season history, so lag 14 exists.
* Observed weather features come from the Part 1 builder, shifted so the features for t0 describe weather up to
  and including t0.
* **Target-day weather** depends on the mode:
  * `simulated_forecast` (operational): observed target-day weather plus Gaussian error that grows with lead time
    (Tmin σ = 1.2 / 1.6 / 2.0 °C, etc.), fixed by the seed. There are **no archived forecasts**, so this is a
    documented forecast-error simulation.
  * `persistence`: the issuance-day weather carried forward. This is the offline fallback and has its own calibration.
  * `oracle`: the true future weather. It is an **experiment only** and is reported separately.
  * `provided`: a real forecast table, as used by `forecast_live()`.
* **WVI features:** environmental, social and infrastructure dimensions plus a "core" index from the Part 2 scorer,
  computed from issuance-time weather. The **resource-scarcity dimension is excluded**: it depends on demand
  history and on current stock and occupancy snapshots, so it would be circular and would leak a static snapshot
  into history. The same reasoning keeps current inventory out of model features entirely.
* Tests check all of the above: target alignment, no split or season crossing, no lag bridging, features unchanged
  when the future is corrupted, and observed-weather features unchanged when future weather changes.

**Dataset size:** 65,970 samples (30 zones × 742 issuance dates × up to 3 horizons):

| Split | Samples | Issuance dates |
|---|---|---|
| train | 46,350 | 2019-11-14 → 2024-02-16 |
| validation | 9,810 | 2024-02-18 → 2025-02-21 |
| test | 9,810 | 2025-02-23 → 2026-02-27 |

## 3. Features (65 per resource; four ablation groups)

| Group | Features |
|---|---|
| history (21) | lags 1/2/3/7/14, rolling 7-day mean and std, 14-day mean, growth (3-day vs 7-day), 7-day OLS trend, season-to-date mean, seasonal naive (target−7), horizon, target day-of-week/weekend/month/day-of-season, cyclical sin/cos |
| weather (26) | 19 observed features (Tmin/Tmax/Tmean, apparent temperature, humidity, wind, precipitation, cloud, anomalies, 3/7-day rolling means, consecutive cold days, cold days in last 7) + 6 target-day forecast variables + forecast Tmin change |
| demographics (14) | population, density, elderly/homeless/low-income/outdoor-worker ratios, priority population, coordinates, road density, shelter accessibility, distance to nearest shelter, **neighbours'** lag-1 and 7-day mean demand (queen adjacency) |
| vulnerability (4) | WVI environmental, social, infrastructure, core |

## 4. Models (`baselines.py`, `models.py`, `training.py`)

* **Naive baselines (mandatory):**
  * persistence (demand on t0)
  * seasonal naive (demand on target−7, the same weekday)
  * 7-day rolling mean

  The "selected naive baseline" is the best of the three on **validation**, chosen per resource and horizon.
  Persistence won in every case.
* **Learned baselines and candidates:** Ridge (median imputation + scaling), Random Forest, HistGradientBoosting
  and XGBoost, each tried with squared-error and Poisson losses.
* **Global direct models:** one per resource, trained across all zones and all three horizons, with the horizon as
  a feature.
* **Monotonic constraints:** HistGB and XGBoost are constrained so demand **cannot decrease** as temperature or
  apparent temperature falls, or as cold-day counts rise. Without them the stress tests were not monotone: a −6 °C
  scenario produced *less* demand than −4 °C, because trees extrapolate erratically beyond the training range. The
  constraints cost 0.1–1.4% validation MAE (measured).
* **Selection protocol:**
  1. Fit on train and choose hyperparameters on validation (2–3 configurations per family).
  2. Re-fit each family's best configuration on rolling-origin folds (train on seasons < S, evaluate on S, for
     S = 2022-23 and 2023-24).
  3. Select per resource by mean MAE over the two folds plus validation.
  4. Evaluate on test **once**, after selection.

| Selection score (MAE) | Ridge | RF | HistGB | **XGBoost** | Persistence |
|---|---|---|---|---|---|
| blankets | 34.77 | 27.82 | 26.68 | **26.66** | 40.91 |
| food packages | 55.88 | 44.97 | 42.70 | **42.55** | 65.45 |
| warm clothing | 24.90 | 20.09 | 19.27 | **18.99** | 29.37 |
| shelter beds | 12.35 | 10.15 | 9.68 | **9.64** | 14.91 |

XGBoost (`count:poisson`) is selected for all four resources. HistGB is within 0.5%. Both deploy cheaply; XGBoost
also serialises to portable JSON and gives exact TreeSHAP without extra dependencies.

**Recursive vs direct.** A recursive h=1 XGBoost model, fed its own predictions, scored test MAE
25.5 / 25.6 / 25.5 for blankets at h1 / h2 / h3, against 24.2 / 27.5 / 27.3 for the direct model. The comparison
favours recursion, because each recursive step reads the **lead-1** simulated weather for the intermediate day,
which is less noisy than lead 2–3. Operationally that information does not exist at issuance. The direct
formulation is kept: it is honest about lead-time weather uncertainty and needs only one model call.

**Deep learning.** `ml/forecasting/deep.py` implements a GRU: a 14-day sequence of log-demand and weather plus a
context MLP, with joint three-horizon softplus output, Poisson loss, train-only scaling and early stopping on
validation. **It was not run in this environment** because PyTorch could not be installed in time, and the
training report records it as `skipped`. It is not needed: the targets are a tabular function of same-day weather
and zone attributes with independent daily noise, which gradient-boosted trees already capture. To run it on Colab:
GPU runtime, then `!pip install torch`, then `!python scripts/train_forecasting.py`. The result appears under
`deep_learning` in `evaluation_metrics.json`. No GRU result is claimed here.

## 5. Test results (2025-02-23 → 2026-02-27; touched once)

Zone level. Improvement is MAE reduction against the selected naive baseline (persistence). "City" means the 30
zones summed per day.

| Resource | Horizon | MAE | RMSE | WAPE | Bias | R² | Impr. vs naive | City WAPE | City impr. |
|---|---|---|---|---|---|---|---|---|---|
| blankets | 24 h | 24.21 | 48.20 | 0.341 | −3.63 | 0.772 | 27.4% | 0.173 | 20.8% |
| blankets | 48 h | 27.49 | 53.89 | 0.383 | −5.09 | 0.718 | 28.6% | 0.243 | 29.4% |
| blankets | 72 h | 27.28 | 52.52 | 0.375 | −4.05 | 0.736 | 34.4% | 0.237 | 41.3% |
| food packages | 24 h | 38.55 | 75.98 | 0.344 | −4.86 | 0.765 | 25.9% | 0.181 | 16.6% |
| food packages | 48 h | 43.41 | 83.24 | 0.382 | −6.06 | 0.721 | 28.8% | 0.254 | 26.5% |
| food packages | 72 h | 43.08 | 83.44 | 0.374 | −5.52 | 0.723 | 27.0% | 0.252 | 37.0% |
| warm clothing | 24 h | 16.91 | 32.67 | 0.345 | −2.10 | 0.770 | 26.7% | 0.172 | 24.0% |
| warm clothing | 48 h | 19.02 | 36.13 | 0.383 | −2.88 | 0.723 | 29.3% | 0.237 | 31.8% |
| warm clothing | 72 h | 18.71 | 35.21 | 0.372 | −2.41 | 0.740 | 28.3% | 0.233 | 41.6% |
| shelter beds | 24 h | 9.17 | 17.51 | 0.372 | −1.59 | 0.742 | 28.6% | 0.193 | 20.4% |
| shelter beds | 48 h | 10.16 | 19.05 | 0.407 | −2.18 | 0.698 | 30.0% | 0.259 | 30.8% |
| shelter beds | 72 h | 10.29 | 19.42 | 0.407 | −1.81 | 0.690 | 23.8% | 0.261 | 32.8% |

Across all horizons, test MAE improves on persistence by **27–30%** (27.3–30.3%) for every resource, and
city-level MAE by 29–34%.

**Under- vs over-prediction.** The models under-predict slightly more often than they over-predict: 47–49% of
zone-days are under-predicted, with an overall bias of −2% to −5% of demand. The mean shortfall on under-predicted
days is larger than the mean excess on over-predicted days:

| Resource | Mean shortfall (under-predicted days) | Mean excess (over-predicted days) |
|---|---|---|
| blankets | 15.3 | 11.0 |
| food packages | 23.6 | 18.1 |
| warm clothing | 10.3 | 7.9 |
| shelter beds | 5.9 | 4.0 |

For essential supplies this argues for planning against the **P90** (the conservative shortage column), not the
point forecast.

**Distribution shift.** Nearly all test samples (9,450 of 9,810) come from the 2025-26 season. Its demand is about
4× the training-season average, driven by a colder real winter. Errors scale with it: blanket MAE is 27.0 in
2025-26 against 6.8 in the 2024-25 portion of test, while WAPE stays similar (0.37 vs 0.30).

## 6. Uncertainty (`uncertainty.py`)

The method is **scaled split-conformal**:
* Models are fit on train. Residual quantiles are calibrated on the **validation** period, per resource × horizon
  × weather mode, with a finite-sample correction.
* Scores are r = (y − ŷ)/(ŷ+1)^p. The exponent p ∈ {0.5, 0.75, 1} is chosen **inside validation** (calibrate on its
  first half, pick the coverage closest to 80% on its second half). p = 1 won everywhere, because the simulated
  noise is multiplicative.
* Using √ŷ (p = 0.5) first gave 74–77% test coverage and only about 40% coverage on high-demand days. This
  diagnosis is what led to p being selected rather than fixed.
* Out-of-distribution inputs (outside the training P0.5–P99.5 of watched weather features) widen intervals ×1.5
  and carry a warning.

| Test P10–P90 coverage (nominal 0.80) | all | 24 h | 48 h | 72 h | top-10% demand days | mean width (units/day) |
|---|---|---|---|---|---|---|
| blankets | 0.800 | 0.812 | 0.780 | 0.809 | 0.744 | 88.3 |
| food packages | 0.792 | 0.806 | 0.764 | 0.806 | 0.773 | 139.0 |
| warm clothing | 0.803 | 0.813 | 0.779 | 0.817 | 0.757 | 61.8 |
| shelter beds | 0.795 | 0.803 | 0.770 | 0.812 | 0.765 | 32.9 |

Coverage on the 90 severe-cold test zone-days (target Tmin < 7 °C) is 0.90–0.94. Coverage on demand surges (actual
≥ 1.5 × last observed) is 0.68–0.73. Surges are under-covered and under-predicted (bias −16 to −48 units). These
are simulated-data calibrations, not validated uncertainty for real need.

## 7. Feature ablation (XGBoost, nested groups; `feature_ablation.csv`)

| Test WAPE | history | + weather | + demographics | + vulnerability |
|---|---|---|---|---|
| blankets | 0.513 | 0.400 | 0.365 | 0.366 |
| food packages | 0.518 | 0.413 | 0.366 | 0.367 |
| warm clothing | 0.527 | 0.405 | 0.366 | 0.367 |
| shelter beds | 0.534 | 0.428 | 0.395 | 0.395 |

* **Weather is the largest gain** (−21% to −22% WAPE).
* Demographics and neighbour demand add a further −7% to −11%.
* **WVI dimensions add nothing measurable** (±0.3%). They are deterministic functions of the same weather and
  demographic inputs. WVI is kept for explanation and prioritisation (Part 2), not as an accuracy source.
* Demand history matters less than it might seem. The no-history fallback reaches almost the same test MAE as the
  full model (blankets 26.31 vs 26.31), because the synthetic generator draws daily noise independently: once
  weather and the zone are known, past demand carries little extra signal. Real demand is likely to be more
  autocorrelated, so this result should not be generalised.

## 8. Robustness (`evaluation_metrics.json` → `robustness`)

| Test | blankets | food | clothing | beds |
|---|---|---|---|---|
| Missing recent history: selected model with NaN history / **no-history fallback** MAE | 39.2 / **26.3** | 60.4 / **41.8** | 25.1 / **18.3** | 13.7 / **10.0** |
| Missing weather (median-imputed) MAE | 58.4 | 97.1 | 41.7 | 21.1 |
| Sudden cold (target Tmin ≥ 3 °C below t0; n = 150) MAE, model / persistence | 40.8 / 52.7 | 65.7 / 78.6 | 29.9 / 39.3 | 14.1 / 19.4 |
| Severe cold (Tmin < 7 °C; n = 90) MAE, model / persistence | 75.8 / 107.4 | 103.6 / 160.6 | 43.6 / 58.4 | 19.4 / 31.4 |
| Demand surge MAE, model / persistence | 41.6 / 62.9 | 58.7 / 90.3 | 29.1 / 44.5 | 19.1 / 28.5 |
| Unseen zones (5-fold zone holdout, validation) MAE, model / persistence / seen-zone | 22.1 / 33.2 / 21.2 | 34.3 / 51.4 / 32.2 | 15.9 / 23.7 / 15.0 | 8.2 / 12.2 / 7.7 |
| +20% population inputs: mean forecast change | +3.5% | +3.9% | +3.7% | +3.2% |
| All temperatures −8 °C (beyond range): mean forecast change, share flagged OOD | +195%, 51% | +190%, 51% | +211%, 51% | +221%, 51% |

**Fallback policy (implemented in `ForecastEngine`):**
* Missing lag-1, roll-7 or lag-14 history uses the **no-history XGBoost fallback**, with its own conformal
  calibration and a warning.
* Missing weather is imputed with **training medians** and flagged. This roughly doubles error, so the flag matters.
* No weather forecast available means **persistence weather** with its own calibration.
* Out-of-distribution inputs give **×1.5 intervals** and a "low confidence" warning.

**Demographic sensitivity.** Zone demographics were constant over the training history, so the models barely
respond to changed population inputs (+3.5% for +20%). The scenario engine therefore applies an explicit,
**assumption-based** scaling for `vulnerable_population_factor` (demand ∝ factor) and reports it in the output.

## 9. Scenario stress tests (`scenarios.py`; issuance 2026-01-12; all HYPOTHETICAL)

How a scenario is applied:
* Δt is applied to the last `duration_days` observed days **and** to the three target days. Apparent temperature
  moves by Δt plus the Part 2 wind coefficient × Δwind.
* All rolling, anomaly and cold-run features and the WVI are recomputed from the modified daily series.
* Supply changes touch **only** the shortage layer.

City demand change, 72 h ahead:

| Scenario | Blankets | Food | Clothing | Beds | Zone-resource pairs changing shortage category | Central unmet demand, 72 h |
|---|---|---|---|---|---|---|
| baseline | 0 | 0 | 0 | 0 | 0 | 6,093 |
| −2 °C, 2 days | +49% | +44% | +57% | +55% | 63 | 14,252 |
| −4 °C, 3 days, +4 km/h wind | +76% | +82% | +86% | +92% | 89 | 25,355 |
| −6 °C, 5 days, +8 km/h wind | +90% | +99% | +95% | +114% | 89 | 29,870 |
| −6 °C + 20% vulnerable population | +138% | +144% | +140% | +168% | 89 | 47,820 |
| −6 °C + 30% less inventory and shelter capacity | +90% | +99% | +95% | +114% | 89 | 45,301 |
| −6 °C + 3,000 blankets & 5,000 food packages | +90% | +99% | +95% | +114% | 86 | 25,382 |

The unmet-demand total mixes units (items and beds) and is only a headline indicator.

* Responses rise steadily with severity.
* The demo date sits at about 9 °C Tmin. The generator's response to cold is steep (demand ∝ comfort − apparent
  temperature), which explains the large percentages.
* Below the training range (−4 °C and colder here) forecasts are flagged out-of-distribution. Tree models plateau
  there, so extreme scenarios most likely **understate** demand.
* Donations and supply shocks leave need unchanged and move only unmet demand. The test suite checks this.

## 10. Shortage assessment (`shortages.py`)

Shortages are computed per zone × resource × window (24/48/72 h):
* **Accessible supply.** By default this is a **provisional allocation**. Each site's *available* stock (stock −
  reserved) is split across zones whose centroid lies within 5 km, in proportion to their central forecast demand.
  A site with no zone in range serves its nearest zone. Each unit is assigned exactly once, so nothing is
  double-counted (tested). Incoming confirmed supply is added to its zone. Explicit `zone_assignments` override the
  provisional split. Shelter capacity is the supply for beds.
* **Demand.** Summed over the window for items, peak over the window for beds. Conservative demand uses per-day
  P90s summed.
* **Outputs:** unmet demand (central and conservative), coverage % and a category:
  * *adequately supplied*: supply ≥ P90
  * *potential*: ≥ central
  * *high*: ≥ 60% of central
  * *critical*: < 60% of central

  These are provisional labels, not official thresholds.

Example on the baseline demo date (issuance 2026-01-12), 72 h window, from `shortage_projections.csv`. Blankets
are in critical shortage in zones Z05, Z06, Z10, Z11, Z12, Z18 and Z24, where demand is high and donation centres
are far away. The largest gap, as generated:

> "Z10 – near Chhota Baghara (demo grid) may need about 546 additional blankets within 72 h: the central forecast of
> total blankets (702 central, 1231 upper) exceeds its provisionally accessible supply (155; coverage 22%).
> Provisional estimate; allocation is decided in Part 4."

**City-wide, supply exceeds demand** for every resource over 72 h. For example, blankets have 16,954 provisionally
accessible against 12,676 central demand. Even so, 7–11 zone-resource pairs per resource are critical. Shortages
here come from **where stock sits, not how much exists**. That is exactly what Part 4's allocation and routing must
solve.

This layer allocates nothing; Part 4 does.

## 11. Explainability (`explainability.py`)

* XGBoost gives exact **TreeSHAP** via `pred_contribs`. Poisson models explain **log demand**, and the response
  states the attribution space. Other model families fall back to group occlusion.
* `explain_forecast(zone, horizon, resource)` returns:
  * contributions by feature group
  * the top 5 features with their values
  * weather signals (observed and forecast)
  * demand trend
  * an explanation sentence built only from computed values
* Notebook §14 shows global group shares and the top features. Weather features (forecast and observed
  temperature, apparent temperature and anomalies) and zone size dominate; history and WVI carry less weight,
  consistent with the ablation. These are model associations, not causal effects.

## 12. Weather forecast integration (`weather_adapter.py`)

* Source: Open-Meteo `/v1/forecast`. Daily `temperature_2m_max/min/mean`, `apparent_temperature_mean`,
  `relative_humidity_2m_mean`, `wind_speed_10m_max` and `precipitation_sum` were all checked live (§21 step 1).
  The timezone is Asia/Kolkata.
* Behaviour:
  * 20 s timeout and 3 retries with backoff
  * disk cache with a 3 h TTL, plus a stale cache used only if the API fails
  * range validation
* `forecast_live()` was verified on **2026-12-18** against the real forecast (Tmin 10.2 → 12.0 °C over 4 days).
  Synthetic demand history ends in Feb 2026, so live forecasts use the **no-history fallback**. Days between the
  weather archive's end (2026-03-31) and today are filled from the forecast's first day. Both facts appear as
  warnings on every record.
* If the network fails, a clearly labelled **HYPOTHETICAL offline scenario** is used instead (January medians
  ± a configurable Δt). This is tested with a simulated network failure.

## 13. Deployment

| | |
|---|---|
| Artifacts | `ml/models/forecasting/`: 4 selected XGBoost JSON models (2.0–7.1 MB each), 4 fallback models (2.0–7.3 MB), `calibration.json`, `feature_schema.json` (features, groups, OOD ranges, medians), `metadata.json` (version, periods, files), `forecasting_config.json`. 36.9 MB in total, well under Lambda's 250 MB unzipped limit. |
| Runtime deps | numpy, pandas, geopandas, scikit-learn, xgboost. No AWS credentials and no GPU. |
| Training | about 4.5 min on an 8-core laptop CPU, plus about 35 s for robustness tests. |
| Inference (warm, median of 3) | `forecast_all_zones` (360 forecasts) 57 ms; `forecast_zone` 31 ms; `estimate_shortages` 84 ms; `explain_forecast` 26 ms; `simulate_scenario` 173 ms. Engine load takes about 2 s (artifacts plus Part 1–2 context). |
| Reproducibility | A full retrain plus regeneration produces identical CSVs and model files (only timestamps differ). |

## 14. Integration for Part 4

```python
from ml.forecasting import ForecastEngine
eng = ForecastEngine.load()
fc  = eng.forecast_all_zones(horizons=[24, 48, 72], issuance_date="2026-01-12")  # or forecast_live()
sh  = eng.estimate_shortages(inventory_snapshot=my_snapshot, horizon=72)
sc  = eng.simulate_scenario({"temperature_delta_c": -4, "duration_days": 3, "inventory_factor": 0.8})
geo = eng.export_geojson(horizon=72)
```

* **Demand to optimise against:** per zone × resource, the window demand `demand_central` and `demand_upper`, or
  the daily `point` / `upper` values. Use `upper` for essentials if a service-level constraint is wanted. For
  shelter beds use the **peak**, as a capacity constraint.
* **Supply:** pass the real inventory as `{"sites": [{"site_id", "latitude", "longitude", "stock": {resource: qty},
  "reserved": {...}}], "incoming": [{"zone_id", "resource", "quantity"}]}`. Part 4 should replace the provisional
  proportional allocation with its own optimised assignment, and can then call `estimate_shortages` with
  `zone_assignments` to report residual shortages.
* Every response carries `model_version`, `data_status: simulation_based`, units and a disclaimer.

## 15. Limitations

1. **Synthetic targets.** Real demand will differ in level, drivers, autocorrelation and noise. Re-fit,
   re-calibrate and re-validate on real distribution records before any operational use.
2. **Simulated forecast weather.** The forecast errors are an assumption: independent, unbiased and Gaussian. Real
   NWP errors during cold waves can be biased. Oracle weather improves MAE by a further 10% (blankets 23.7 vs
   26.3), which bounds what better weather forecasts could add.
3. **Distribution shift and extremes.** The test season is far above the training seasons. Surges and the top-10%
   of days are under-predicted and under-covered (68–77%). Out-of-range cold is flagged, and forecasts there are
   probably too low.
4. **Static inventory snapshots** are applied as if current. Shortages are conditional and provisional.
5. **A single city weather point**, so there is no spatial weather variation between zones.
6. **The GRU was not executed** in this environment (see §4).
7. **Ethics.** Forecasts and labels inform preparation. They must never ration or deny aid, and final decisions
   remain with human coordinators.
