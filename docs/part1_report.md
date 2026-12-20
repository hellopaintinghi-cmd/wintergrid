# WinterGrid — Part 1 Report: Dataset Collection & Preprocessing

**City:** Prayagraj, Uttar Pradesh, India · **Seed:** 42 · **Pipeline:** `python scripts/run_data_pipeline.py`

## 1. What was built
* A reusable package, `ml/preprocessing/`:
  * `common.py`: config, HTTP with retries/backoff and disk cache, haversine
  * `weather.py`: Open-Meteo fetch and cleaning
  * `geo.py`: tiled Overpass queries and the demo grid
  * `synthetic.py`: seeded generators
  * `features.py`: leakage-safe features and splits
  * `pipeline.py`: orchestration and manifest
* Thin CLIs in `scripts/`, configuration in `configs/data_config.yaml`, validation tests in `tests/`, and an EDA notebook in `ml/notebooks/`.

## 2. Datasets produced
| file | rows × cols | type |
|---|---|---|
| data/raw/weather_history.csv | 2,647 × 18 (2019-01-01 → 2026-03-31) | real |
| data/processed/zones.geojson | 30 × 15 | derived (demo grid + OSM) |
| data/processed/road_network.geojson | 11,942 × 6 | real (OSM) |
| data/processed/demographics.csv | 30 × 20 | estimated + synthetic |
| data/processed/resource_inventory.csv | 12 × 14 | synthetic |
| data/processed/shelters.csv | 20 × 16 | synthetic |
| data/processed/volunteers.csv | 150 × 11 | synthetic |
| data/synthetic/resource_demand.csv | 25,335 × 8 (raw, with injected issues) | synthetic |
| data/processed/wintergrid_master.csv | 23,790 × 71 | mixed |
| train / validation / test | 16,650 / 3,570 / 3,570 × 71 | mixed |

Coverage: 7 complete winter seasons (Nov–Feb, 2019-20 → 2025-26) × 30 zones.

## 3. Cleaning results
* Weather: 0 duplicates, 0 gaps, 0 out-of-range values. ERA5 is complete, but the checks and a ≤3-day interpolation are in place.
* Demand: 38 exact duplicates and 37 conflicting key duplicates were dropped (first occurrence kept). 101 negative values were set to null. 505 missing values were interpolated within each zone and season, and those rows are flagged with `target_imputed`.
* Validated: coordinates fall inside the bounding box; demographic counts are ≤ population; ratios are in [0, 1]; shelter occupancy is ≤ capacity; IDs are referentially consistent.

## 4. Leakage controls
* Forecast origin is the end of day t−1. Weather features are `lag1` values or rolling windows shifted by one day.
* Demand lags are computed within each (zone, season), so 1 November never sees February of the previous winter.
* The anomaly climatology is fitted on **training dates only** (≤ 2024-02-17).
* Same-day weather and demand never appear as features. Same-day demand exists only as `target_*`.
* Splits are chronological by date (70/15/15), and each date keeps all 30 zones in the same split:
  * train 2019-11-08 → 2024-02-17
  * validation 2024-02-18 → 2025-02-22
  * test 2025-02-23 → 2026-02-28
* Tests check these properties numerically (lag equality, rolling-window recomputation, no date overlap).

## 5. Key EDA observations
* Cold spells (Tmin < 10 °C) concentrate from late December to mid January. Their number varies strongly by season, with 2024-25 the mildest in this record.
* Estimated population concentrates in the central grid (Z08–Z10, Z13–Z16, Z24, Z28). River and floodplain cells (Z05, Z11 near the Ganga/Sangam) are sparse because OSM shows almost no roads there.
* Synthetic demand correlates strongly with the previous day's apparent temperature, cold persistence and its own lags. This is expected by construction.

## 6. Known limitations
1. **Zones are a synthetic grid**, not wards. Population is an estimate allocated by road density. Humanitarian attributes and all operational data are synthetic. Any model trained on them learns the generator's assumptions.
2. Weather is ERA5 reanalysis at one grid point for the whole city. There is no intra-city temperature variation and no station bias correction.
3. No archived weather **forecasts** are available. Part 2 uses t−1 observations. A production system should add next-day NWP forecasts (e.g. the Open-Meteo forecast API) as inputs.
4. Static snapshots (stock, shelter capacity) are applied to the whole history. The tests do not catch this kind of anachronism.
5. Overpass is rate-limited and flaky. The first run can take minutes, and later runs use the cached extract.
6. Distances are straight-line (haversine), not road-network travel times. The road GeoJSON is ready for routing in the optimisation part.

## 7. Readiness for Part 2
**Ready.** The master and split files are complete (no NaNs) and leakage-checked, with four count targets and 62 features. They are documented in `data_dictionary.md` and fingerprinted in `data_manifest.json`, so XGBoost demand forecasting can start directly from `data/processed/train.csv` / `validation.csv` / `test.csv`.
