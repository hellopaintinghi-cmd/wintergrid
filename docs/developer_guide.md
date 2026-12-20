# Developer guide

AWS-powered humanitarian relief coordination for winter. WinterGrid predicts winter vulnerability, forecasts blanket, food, clothing and shelter-bed demand, optimises distribution and coordinates volunteers. The demonstration city is **Prayagraj, India**.

> All commands run from the project root. The project overview is in the [README](../README.md).

## Project layout
```
frontend/            # Part 6 web application (React, TypeScript, MapLibre)
backend/app/         # Part 5 API (api/, auth/, services/, repositories/, events/, workers/), Part 7 copilot (ai/)
aws/                 # SAM template, container image, deployment guide
ml/preprocessing/    # Part 1 data pipeline package
ml/vulnerability/    # Part 2 WVI engine (index, normalization, scenarios, uncertainty, spatial, inference, ...)
ml/forecasting/      # Part 3 forecasting engine (dataset, features, models, uncertainty, shortages, scenarios, inference, ...)
optimization/        # Part 4 engine (allocation/, routing/, simulation/, engine, evaluation, spatial, explainability)
ml/notebooks/01_data_collection_and_eda.ipynb, 02_vulnerability_intelligence.ipynb, 03_resource_demand_forecasting.ipynb
ml/models/vulnerability/  # fitted normalisation, feature schema, scoring config
ml/models/forecasting/    # XGBoost models (JSON), fallbacks, conformal calibration, feature schema, metadata
data/processed/vulnerability/  # zone scores, dimension scores, scenarios, uncertainty, GeoJSON, metrics
data/processed/forecasting/    # forecasts, intervals, shortages, scenarios, metrics, ablation, GeoJSON
data/raw/            # real downloaded data (weather, OSM extract)
data/processed/      # cleaned datasets, master, splits, manifest
data/synthetic/      # generated demand (with injected quality issues)
data/cache/          # API response cache (git-ignored)
scripts/             # CLI entry points
configs/data_config.yaml, vulnerability_config.yaml, forecasting_config.yaml
tests/test_data_validation.py, test_vulnerability.py, test_forecasting.py
docs/                # data_sources.md, data_dictionary.md, part1_report.md, part2_report.md, part3_report.md
```

## Setup (macOS)
Requires Python 3.11+ (tested on 3.14). No API keys are needed: Open-Meteo and OpenStreetMap Overpass are public APIs.
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # optional; Part 1 needs no secrets
```

## Run
```bash
python scripts/run_data_pipeline.py          # full pipeline (uses caches)
python scripts/run_data_pipeline.py --refresh # re-download weather + OSM
python scripts/fetch_weather.py              # weather only
python scripts/generate_synthetic_data.py --seed 42   # synthetic datasets only
pytest -q tests/test_data_validation.py      # 27 validation tests
```

## Part 2 — Winter Vulnerability Index (WVI)
The WVI is a transparent 0–100 composite of environmental exposure (35%), social susceptibility (30%), infrastructure accessibility (20%) and resource scarcity (15%). The weights are provisional demonstration settings. Normalisation is fitted on the training split only.

It provides:
* exact per-feature contributions and grounded explanations
* Monte Carlo sensitivity ranges
* a hypothetical cold-wave scenario engine
* spatial analysis and MapLibre-ready GeoJSON
* a JSON inference API (`ml.vulnerability.VulnerabilityEngine`)

ML surrogates and clustering are evaluated as experiments only (see [docs/part2_report.md](part2_report.md)).
```bash
python scripts/train_vulnerability.py      # fit normalisation, score 23,790 zone-days, profiling, surrogate experiments
python scripts/simulate_vulnerability.py   # 5 hypothetical scenarios (+ --scenario '{...}' for custom)
python scripts/evaluate_vulnerability.py   # uncertainty, sensitivity, spatial, zone_scores.csv, GeoJSON, latency
pytest -q tests/                           # 55 tests (Part 1 + Part 2)
```
```python
from ml.vulnerability import VulnerabilityEngine
engine = VulnerabilityEngine.load()
engine.explain_zone("Z13", "normal_winter")
engine.simulate_scenario({"id": "cw", "temperature_delta_c": -6, "duration_days": 4})
```
> WVI is decision support over partly synthetic data. It must never be used to deny assistance, and final decisions stay with human coordinators.
The first run calls Overpass, which is often overloaded, and can take a few minutes because of retries. Completed queries are cached, so re-running continues where it stopped.

## Part 3 — Demand & shortage forecasting
Forecasts blankets, food packages, warm clothing and shelter beds per zone, 24/48/72 h ahead, with P10–P90 intervals. There is one global XGBoost model per resource (direct multi-horizon, Poisson loss, monotone in temperature). Intervals use scaled split-conformal calibration on the validation period.

On the test period the models beat persistence by **27–30% MAE** (city level 29–34%). P10–P90 coverage is **0.79–0.80**. These figures come from *synthetic* demand; see [docs/part3_report.md](part3_report.md).

Other features:
* a provisional shortage layer that counts inventory once
* hypothetical cold-wave and supply scenarios
* TreeSHAP explanations
* live Open-Meteo forecast integration, with a labelled offline fallback
```bash
python scripts/train_forecasting.py      # baselines, model search, backtests, calibration, ablation, robustness (~5 min CPU)
python scripts/generate_forecasts.py     # demo forecasts, shortages, 7 scenarios, GeoJSON, latency
python scripts/generate_forecasts.py --live   # forecast from today's real Open-Meteo weather forecast
python scripts/simulate_demand.py --scenario '{"temperature_delta_c": -4, "duration_days": 3}'
python scripts/evaluate_forecasting.py   # metric table + artifact reload check
pytest -q tests/                         # all tests of Parts 1–5
```
```python
from ml.forecasting import ForecastEngine
eng = ForecastEngine.load()
eng.forecast_all_zones(horizons=[24, 48, 72])          # demo issuance 2026-01-12 (test period)
eng.estimate_shortages(inventory_snapshot=None, horizon=72)
eng.explain_forecast("Z09", horizon=48, resource="blankets")
eng.simulate_scenario({"temperature_delta_c": -4, "duration_days": 3})
```
PyTorch is optional. It is only needed for the GRU comparison in `ml/forecasting/deep.py`, which is best run on a Colab GPU: `pip install torch`, then retrain.

## Part 4 — Relief allocation & route optimisation
Turns forecasts into a **proposed** plan: which centre sends what to where, which volunteer carries it, when, and along which OpenStreetMap roads. OR-Tools decides quantities, then builds capacitated pickup-and-delivery routes with opening hours, shifts and vehicle limits. An independent checker must pass every plan before it is returned. People approve plans; the software never dispatches or denies aid.

Results on *synthetic* data (details, including where the optimiser does **not** win, in [docs/part4_report.md](part4_report.md)):
* **Normal winter:** all 41,590 items are deliverable. Simple rules that move stock city-wide achieve this too.
* **Severe cold wave (hypothetical):** 66% of demand can be met and stock is the limit. `balanced` keeps every zone above 60%; first-come-first-served leaves 39 of 90 zone–resource pairs critical.
```bash
python scripts/build_road_graph.py       # road graph + travel matrix (seconds)
python scripts/optimize_resources.py     # one plan: tables + GeoJSON
python scripts/evaluate_optimization.py  # 4 baselines x 4 strategies x 4 scenarios (~10 min CPU)
python scripts/simulate_reallocation.py  # 10 replanning events
```
```python
from optimization import OptimizationEngine
engine = OptimizationEngine.load()
plan = engine.optimize(horizon=72, strategy="balanced", demand_mode="conservative")
engine.get_assignment_details(plan.plan_id)
new = engine.reoptimize(plan, {"type": "volunteer_cancelled", "volunteer_id": "V009", "at": "D1 12:00"})
engine.change_summary(new); engine.export_geojson(new)
```
Settings are in `configs/optimization_config.yaml`.

### Google Colab
Upload or clone the project folder (for example to `/content/drive/MyDrive/wintergrid`), open any notebook in `ml/notebooks/` (01 to 04), and adjust `PROJECT_PATH` in the first cell if needed. The notebook installs the requirements and runs the pipeline if the outputs are missing.

## Data at a glance
| | type |
|---|---|
| Daily weather 2019–2026 (Open-Meteo ERA5) | **real** |
| Roads and locality names (OpenStreetMap) | **real** |
| 30 demo zones (6×5 grid) | derived |
| Zone population | **estimated** |
| Vulnerability attributes, donation centres, shelters, volunteers, demand | **synthetic** (seed 42) |

See [docs/data_sources.md](data_sources.md), [docs/data_dictionary.md](data_dictionary.md) and [docs/part1_report.md](part1_report.md). Every output is fingerprinted in `data/processed/data_manifest.json`.

## Configuration
Everything is in `configs/data_config.yaml`: the city and bounding box, date range, weather variables, Overpass endpoints and retries, grid size, synthetic counts and ratio ranges, demand-generator coefficients, injected quality-issue rates, and split ratios. To use a different config, set `WINTERGRID_CONFIG` or pass `--config`.

## Data licences
Weather: Open-Meteo (CC BY 4.0), ERA5 by Copernicus/ECMWF. Map data © OpenStreetMap contributors (ODbL).

## Part 5 — Backend
FastAPI service with atomic stock reservations, plan approval, volunteer deliveries, events, reallocation proposals, notifications and audit. It runs fully offline on DynamoDB Local; no Docker, Java or AWS account is needed.
```bash
pip install -r backend/requirements-dev.txt
```
```bash
python scripts/start_backend.py
```
The first start downloads AWS's DynamoDB emulator (42 MB, checksum verified) into `.local/`. Open http://127.0.0.1:8000/api/v1/docs, get a token from `POST /dev/token` with `{"user": "dev-coordinator-1"}` and press **Authorize**. With Docker, `docker compose up --build` is an alternative (not tested here).

```bash
python scripts/demo_concurrent_claims.py   # 100 blankets, simultaneous claims for 70 and 50, then a stress test
```
```bash
python scripts/demo_relief_workflow.py     # cold wave → plan → approval → delivery → reallocation (about 2 min)
```
```bash
pytest -q tests/                           # 405 tests (about 2 min)
```
Read [docs/part5_report.md](part5_report.md) for results and limits, [docs/api_contract.md](api_contract.md) for the API, [docs/database_design.md](database_design.md), [docs/aws_architecture.md](aws_architecture.md) and [aws/deployment.md](../aws/deployment.md).

## Part 6 — Web application and digital twin
![Digital twin](screenshots/03-digital-twin.png)

A live map of need, stock and routes, a scenario simulator, plan review and approval, and own pages for donation centres, shelters and volunteers (phone first). Needs Node 22 or newer.

Terminal 1, the backend:
```bash
python scripts/start_backend.py
```
Terminal 2, once per database, the two proposals for the guided demo (about 4 minutes):
```bash
python scripts/prepare_demo.py
```
Terminal 2, the web application:
```bash
cd frontend && npm install && npm run dev
```
Open http://127.0.0.1:5173, choose **Explore the demo**, sign in as NGO coordinator and start **Guided demo** in the sidebar. The demo accounts exist only on a local backend and have no passwords.

More: [frontend/README.md](../frontend/README.md), [docs/part6_report.md](part6_report.md).

## Part 7 — Copilot
![Copilot](screenshots/21-copilot-scenario.png)

Answers questions about need, shortages, plans and scenarios with role-checked tools on the existing services, writes a relief briefing, and drafts calculations that start only after a coordinator confirms them. It cannot approve, reserve, cancel or change anything.

It works without any account: fixed rules then choose the data and the wording, and every answer says so. To let a language model write the text, set a provider in the terminal that starts the backend. Create the key in Google AI Studio; a Gemini app subscription does not include API access.
```bash
export WINTERGRID_AI_PROVIDER=gemini
```
```bash
read -rs "GEMINI_API_KEY?Key: " && export GEMINI_API_KEY
```
```bash
python scripts/start_backend.py
```
With the Gemini free tier, Google may use the sent data to improve its products. WinterGrid sends only demo data here, no pickup codes and no names. Amazon Bedrock is the alternative for AWS: `WINTERGRID_AI_PROVIDER=bedrock` (paid per token).

Demonstration on an isolated stack (about 2.5 minutes):
```bash
python scripts/demo_copilot.py
```
Details, security and limits: [docs/part7_report.md](part7_report.md).
