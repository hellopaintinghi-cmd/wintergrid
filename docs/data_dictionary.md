# WinterGrid — Data Dictionary (Part 1)

Conventions: snake_case columns; units in the suffix (`_c` °C, `_kmh`, `_mm`, `_pct`, `_km`, `_km2`); dates are ISO `YYYY-MM-DD` in Asia/Kolkata; coordinates are WGS84 (EPSG:4326). IDs are consistent across every file: `Z01–Z30` (zones), `DC01–DC12` (donation centres), `SH01–SH20` (shelters), `V001–V150` (volunteers).

## weather_history.csv (raw, real; 1 row per day)
| column | description |
|---|---|
| date | local calendar day |
| temp_max_c / temp_min_c / temp_mean_c | 2 m air temperature, daily max / min / mean |
| apparent_temp_max_c / _min_c / _mean_c | "feels-like" temperature (wind, humidity, radiation) |
| humidity_mean_pct | mean relative humidity at 2 m |
| wind_speed_max_kmh / wind_speed_mean_kmh | 10 m wind speed |
| precipitation_mm | daily total precipitation |
| cloud_cover_mean_pct | mean total cloud cover |
| grid_latitude / grid_longitude / grid_elevation_m | reanalysis grid cell actually used |
| source, data_type | provenance (`real`) |

## zones.geojson (30 polygons)
`zone_id`, `zone_name` (always ends "(demo grid)"), `grid_row`/`grid_col` (row 1 = north), `area_km2`, `centroid_lat`/`centroid_lon`, `road_length_km`, `major_road_length_km` (motorway–tertiary), `road_density_km_per_km2`, `nearest_osm_locality`, `road_data_source`, `boundary_type` (`synthetic_demo_grid`), `data_type`.

## demographics.csv (1 row per zone)
| column | description |
|---|---|
| population, population_density_per_km2 | estimated residents, people/km² |
| households | population ÷ ~5 persons/household |
| elderly_population, homeless_population, outdoor_workers | counts (synthetic) |
| low_income_households | households below a notional poverty line (synthetic) |
| elderly_ratio, homeless_ratio, outdoor_worker_ratio | count ÷ population |
| low_income_household_ratio | low_income_households ÷ households |
| centrality_index | 0–1, 1 = nearest the city centre |
| shelter_accessibility_score | 0–1: 0.6 × min(1, beds within 5 km ÷ homeless) + 0.4 × exp(−distance to nearest shelter ÷ 2 km) |
| dist_nearest_shelter_km, shelter_beds_within_radius | from zone centroid (haversine), radius 5 km |
| population_weight_basis | `osm_road_density` or `distance_to_centre` |
| population_data_type / data_type | `estimated` / `synthetic` |

## resource_inventory.csv (donation centres)
`centre_id`, `centre_name`, `zone_id`, `latitude`, `longitude`, `blankets_stock`, `food_packages_stock`, `warm_clothing_stock`, `available_stock_total` (sum of the three), `storage_capacity_units`, `vehicle_count`, `vehicle_capacity_units` (relief units per trip, all vehicles), `operating_hours`, `data_type`.

## shelters.csv
`shelter_id`, `shelter_name`, `zone_id`, `latitude`, `longitude`, `capacity_beds`, `current_occupancy` (snapshot), `occupancy_rate`, `blankets_required`, `food_packages_required_daily`, `warm_clothing_required`, `opening_time`, `closing_time`, `is_24x7`, `has_heating`, `data_type`.

## volunteers.csv
`volunteer_id`, `home_zone_id`, `latitude`, `longitude`, `availability` (weekdays/weekends/evenings/flexible), `available_hours_per_week`, `vehicle_type` (none/bicycle/two_wheeler/car/van), `vehicle_capacity_units`, `assignment_status` (available/assigned/inactive), `assigned_centre_id` (only when assigned), `data_type`.

## resource_demand.csv (synthetic raw; zone × winter day)
`zone_id`, `date`, `season` (e.g. `2023-24`, Nov–Feb), `blankets_demand`, `food_packages_demand`, `warm_clothing_demand`, `shelter_beds_demand` (units requested that day), `data_type`. **Contains injected quality issues** (about 0.4% missing, 0.1% negative and 0.3% duplicate rows) that the pipeline cleans.

## wintergrid_master.csv / train.csv / validation.csv / test.csv
One row per zone per winter day. The first 7 days of each season are dropped so that 7-day lags exist. **Every feature for date *t* uses data up to *t−1* only.**

| group | columns |
|---|---|
| identifiers | zone_id, date, season, split |
| calendar | day_of_season, day_of_week (0 = Mon), is_weekend, month |
| weather, previous day | temp_{min,max,mean}_c_lag1, apparent_temp_{min,mean,max}_c_lag1, humidity_mean_pct_lag1, wind_speed_{max,mean}_kmh_lag1, precipitation_mm_lag1, cloud_cover_mean_pct_lag1, diurnal_range_c_lag1 |
| anomalies | temp_anomaly_c_lag1, tmin_anomaly_c_lag1: departure from a ±7-day-smoothed day-of-year climatology **fitted on training dates only** |
| rolling (windows end at t−1) | temp_mean_roll{3,7}_c, temp_min_roll{3,7}_c, apparent_temp_mean_roll{3,7}_c, temp_anomaly_roll{3,7}_c, precipitation_sum_7d_mm, cold_days_last_7d |
| cold persistence | consecutive_cold_days_lag1: run of days with Tmin < 10 °C ending at t−1 |
| zone static | population, area_km2, population_density_per_km2, elderly_ratio, homeless_ratio, low_income_household_ratio, outdoor_worker_ratio, road_density_km_per_km2, centroid_lat, centroid_lon |
| access & resources | dist_nearest_donation_centre_km, dist_nearest_shelter_km, donation_centres_within_radius, shelters_within_radius, shelter_beds_within_radius, {blankets,food_packages,warm_clothing}_stock_per_1000_pop, resource_stock_per_capita, shelter_accessibility_score |
| demand history (within zone-season) | {item}_lag1, {item}_lag7, {item}_roll7_mean (mean of t−7..t−1), shelter_occupancy_pressure_lag1 = shelter_beds_lag1 ÷ beds within 5 km |
| targets (same day t) | target_blankets, target_food_packages, target_warm_clothing, target_shelter_beds |
| quality flag | target_imputed: at least one target on this row was interpolated during cleaning |

`{item}` ∈ blankets, food_packages, warm_clothing, shelter_beds.

## data_manifest.json
Seed, config path, city settings, OSM endpoint and timestamp, leakage policy, per-file metadata (path, type, source, rows, columns, bytes, SHA-256), cleaning reports, split date ranges, feature and target lists, and per-column provenance.

## Part 4 outputs (`data/processed/optimization/`)
All are simulated proposals. Times are estimates; `D1 08:21` means day 1 of the plan.

| File | Content |
|---|---|
| `allocation_plan.csv` | items per centre → destination |
| `volunteer_assignments.csv` | one row per load: volunteer, vehicle, items, times, priority, status, explanation |
| `route_summary.csv` | one row per volunteer and day |
| `route_network.geojson`, `facilities.geojson`, `optimized_coverage.geojson` | map layers (EPSG:4326) |
| `remaining_shortages.csv` | unmet need with the reason (header only when everything is covered) |
| `shelter_bed_placement.json` | suggested bed placement for the peak night |
| `scenario_results.csv`, `baseline_comparison.csv`, `fairness_metrics.csv` | metrics per method and scenario |
| `optimization_metrics.json`, `runtime.json` | differences, stress tests, solver stages, timings |
| `reallocation_events.json` | effect of each simulated event |
| `plan.json` | the full plan with its input snapshot |
