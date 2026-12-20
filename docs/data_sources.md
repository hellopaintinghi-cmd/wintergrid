# WinterGrid — Data Sources & Provenance (Part 1)

Each dataset is labelled **real**, **derived**, **estimated** or **synthetic**. The label is in each file's `data_type` column and in `data/processed/data_manifest.json`, which also stores SHA-256 hashes, row counts and per-column provenance for the master dataset.

| Dataset | Type | Source | Licence / notes |
|---|---|---|---|
| `data/raw/weather_history.csv` | **real** | [Open-Meteo Historical Weather API](https://open-meteo.com/en/docs/historical-weather-api) (`archive-api.open-meteo.com`). Daily aggregates in Asia/Kolkata time for 25.4358 N, 81.8463 E, from 2019-01-01 to 2026-03-31. | CC BY 4.0 (Open-Meteo). The values are **ERA5 / ERA5-Land reanalysis** (Copernicus/ECMWF) on a ~9–25 km grid. They are model reanalysis, not station observations. |
| `data/raw/osm_prayagraj_overpass.json`, `data/processed/road_network.geojson` | **real** | OpenStreetMap via the Overpass API: roads (motorway → residential) and named localities (suburb/neighbourhood/quarter/locality) inside the demo bounding box. The OSM snapshot timestamp is in the manifest. | © OpenStreetMap contributors, ODbL 1.0 |
| `data/processed/zones.geojson` | **derived** | A 6 × 5 rectangular **demonstration grid** (30 zones). Prayagraj municipal ward boundaries are not in OSM (checked admin levels 7–10), so these zones are synthetic boundaries. Road length/density comes from OSM. Each name ("near X") uses the nearest OSM locality within 3 km as a hint only. | Not official wards |
| `data/processed/demographics.csv` — `population`, `population_density_per_km2` | **estimated** | The total (1.2 M) is an order-of-magnitude assumption consistent with the Census of India 2011 urban agglomeration. It is allocated to zones in proportion to OSM road density, with a floor and lognormal jitter. | Not census ward counts |
| `data/processed/demographics.csv` — elderly, homeless, low-income, outdoor workers, households | **synthetic** | Drawn from configured ratio ranges (`configs/data_config.yaml → synthetic`), tilted by distance to the city centre. | Assumptions, not observations |
| `data/processed/resource_inventory.csv` (12 donation centres) | **synthetic** | Seeded generator. Locations are sampled inside zones, weighted by population. Names are generic ("Demo Donation Centre NN"). | Does not represent any real organisation |
| `data/processed/shelters.csv` (20 shelters) | **synthetic** | Seeded generator, weighted by homeless population. | Not real night-shelter (rain basera) locations |
| `data/processed/volunteers.csv` (150 volunteers) | **synthetic** | Seeded generator | No real people |
| `data/synthetic/resource_demand.csv` | **synthetic** | Negative-binomial generator. It is driven by **real same-day weather** and synthetic at-risk population, with persistence, rain, wind, weekend and mild trend effects. It contains deliberately injected missing, negative and duplicate records. | Patterns reflect generator assumptions |
| `data/processed/wintergrid_master.csv` + splits | **mixed** | Merge of the above. Per-column provenance is in `data_manifest.json → column_provenance`. | |

## Reproducibility
* Random seed **42** (`project.random_seed`). Each synthetic dataset uses its own stream (seed + offset), so changing one count does not reshuffle the others. Re-running the pipeline produces byte-identical CSVs.
* API responses are cached in `data/cache/`. The merged OSM extract is stored in `data/raw/`, so later runs work offline.
* If Overpass is unavailable on the very first run, zones are still built. Population is then allocated by distance to the centre instead (`population_weight_basis` records which), and `road_data_source = "unavailable"`.

## Not used (and why)
* Census ward-level tables for Prayagraj: no reliable machine-readable ward boundaries or ward-level tables could be found, so no numbers were invented and attributed to the Census.
* IMD station observations: there is no keyless public API for them. ERA5 via Open-Meteo is used instead.
