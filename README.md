# WinterGrid

**Because warmth shouldn't be a matter of luck.**

WinterGrid helps relief organisations decide where blankets, food, warm clothing and shelter beds should go in a cold wave. It estimates need, shows shortages, proposes fair deliveries and keeps the stock correct when many teams act at once. People approve every plan. The demonstration city is Prayagraj, India.

![Digital twin of the demonstration city](docs/screenshots/03-digital-twin.png)

> **Status:** **[live on AWS](https://main.d2sm4vl9um2xtu.amplifyapp.com)** as a demonstration with invited accounts; 49 of 49 checks pass there. No live AI model has been called yet, so the assistant answers by fixed rules and says so. See the [readiness report](docs/submission/readiness_report.md).
>
> **Data:** weather and roads are real. Population is estimated. Stock, shelters, volunteers and demand are **synthetic**. WinterGrid has not helped real people yet, and nothing here claims that.

## The problem
In a cold wave, relief often goes to whoever asks first or is closest. Two teams can promise the same blankets, and a plan is outdated when a shelter fills up. In our simulation of a severe cold wave, first come, first served meets as much need overall as the best method, but leaves at least one zone with nothing.

![Simulated results](docs/diagrams/results_severe_cold.png)

## What makes it different
- **Fairness is measured.** Every plan shows the worst-served zone next to the total and is compared with four simple methods, including when a simple method is as good.
- **Stock cannot be promised twice.** Each reservation is one database transaction. Repeated requests have no second effect.
- **Plans adapt.** A changed need starts a new calculation. Loads already on the road stay untouched, and a coordinator reviews the differences.
- **Uncertainty and origin are visible.** Forecasts have ranges, and data is labelled as real, estimated, synthetic or simulated.
- **The assistant cannot act.** It explains results with role-checked tools. It cannot approve, reserve or change anything.

## How it works
1. A vulnerability index (0 to 100) combines weather exposure, population at risk, housing and access to help.
2. XGBoost models forecast demand for 24, 48 and 72 hours with a P10 to P90 range.
3. OR-Tools divides the stock fairly and builds routes on OpenStreetMap roads, within vehicle limits, shifts and opening hours.
4. A coordinator approves, and stock is reserved atomically. Volunteers claim, collect with a code and deliver.

| Cold wave simulator | Assistant | Volunteer |
|---|---|---|
| ![Cold wave simulator](docs/screenshots/05-simulator.png) | ![Assistant](docs/screenshots/21-copilot-scenario.png) | ![Volunteer on a phone](docs/screenshots/12-volunteer-transit.png) |

## Architecture
![Architecture](docs/diagrams/architecture.png)

The AWS backend is one template, [aws/template.yaml](aws/template.yaml). Diagram sources are in [docs/diagrams](docs/diagrams).

| AWS service | Purpose |
|---|---|
| Amplify Hosting | Website with HTTPS and security headers |
| Cognito | Sign-in and four roles; accounts by invitation only |
| API Gateway | Token check, throttling, one allowed website |
| Lambda | API, optimiser, event handlers, publisher, sweeper from one container image |
| DynamoDB | Stock, reservations, plans and audit trail; transactions prevent double promises |
| EventBridge, SQS | Reliable background work with retries and a dead-letter queue |
| S3 | Plan documents and maps, private, short-lived links |
| CloudWatch, SNS, Budgets | Logs, alarms and cost warnings (e-mail optional) |
| Bedrock | Optional language model for the assistant |

## Measured results
| What | Result | Where |
|---|---|---|
| Demand forecast | Mean absolute error 27 to 30% lower than repeating the last value | Held-out test period, **synthetic demand** |
| Forecast range | P10 to P90 contains 79 to 80% of values (target 80%) | Same test period |
| Severe cold wave, 72 h | 66% of need met; worst zone 65%; no critical gap. First come, first served: 66%, 0%, 39 critical gaps | Simulation |
| Strong simple method | **Proportional shares are as fair** (66%, 65%, no critical gap). WinterGrid drives 3.7% less | Same simulation |
| Simultaneous claims | 70 and 50 of 100 blankets: one succeeds, the other is refused | **AWS** |
| Load on one stock | 1,875 requests, 60 at a time, for 1,000 blankets: exactly 1,000 reserved | DynamoDB Local |
| Load on AWS | 250 requests, 20 at a time: exactly 1,000 reserved; slowest 16 s because the account allows 10 parallel runs | **AWS** |
| Whole operation | 49 of 49 checks, from sign-in to audit | **AWS** |
| Cloud entry points | 24 of 24 checks in production mode, inside the built container | Emulators, **not AWS** |
| Automated tests | 409 backend, 28 interface, 20 browser | Local |

Vulnerability ranks depend on assumptions: the top group is stable, the middle order is not. Details are in [evaluation results](docs/submission/evaluation_results.md).

## Run it
Needs macOS or Linux, Python 3.11 or newer and Node 22 or newer. No cloud account or key is needed.
```bash
python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt -r backend/requirements-dev.txt
```
Terminal 1, the backend (loads AWS's DynamoDB emulator once, 42 MB):
```bash
python scripts/start_backend.py
```
Terminal 2, two stored plans for the guided demo (about 4 minutes):
```bash
python scripts/prepare_demo.py
```
Terminal 2, the website:
```bash
cd frontend && npm install && npm run dev
```
Open http://127.0.0.1:5173, choose **Explore the demo**, sign in as NGO coordinator and start **Guided demo**. For a clean start, run the backend with `--fresh`.

## Test it
```bash
pytest -q tests/
```
```bash
cd frontend && npm run lint && npm test && npm run build && npm run e2e
```
```bash
python scripts/verify_deployment.py --local --workflow
```
```bash
python scripts/check_lambda.py
```

## Put it on AWS
The steps, costs, tests and removal are in [aws/deployment.md](aws/deployment.md). Every step that changes an account needs its account number as permission.
```bash
python scripts/deploy_aws.py costs
```

## Technology
React, TypeScript, Vite, Tailwind, MapLibre, Playwright · FastAPI, Pydantic, boto3 · XGBoost, scikit-learn, pandas · OR-Tools, NetworkX, GeoPandas · AWS SAM

## Documentation
[Developer guide](docs/developer_guide.md) · [API](docs/api_contract.md) · [Database](docs/database_design.md) · [AWS architecture](docs/aws_architecture.md) · [Data sources](docs/data_sources.md) · [Data dictionary](docs/data_dictionary.md) · Reports [1](docs/part1_report.md) [2](docs/part2_report.md) [3](docs/part3_report.md) [4](docs/part4_report.md) [5](docs/part5_report.md) [6](docs/part6_report.md) [7](docs/part7_report.md) · [Hackathon files](docs/submission)

## Limits
- Forecast accuracy shows how well the models recover simulated demand, not real demand.
- The 30 zones are a grid, not official wards. Travel times are estimates without live traffic.
- Large plans stop at a time limit: the result is checked and valid, but not proven optimal.
- The AWS account allows 10 parallel Lambda runs, so many simultaneous visitors see delays. The real bill is not known yet. No external security review was done.

## Next
Work with a relief organisation to replace synthetic data with real, consented data; compare forecasts with real demand; add Hindi and offline use for volunteers; test with real users.

## Data and attribution
Weather: [Open-Meteo](https://open-meteo.com) (CC BY 4.0), ERA5 by Copernicus/ECMWF. Map data © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors (ODbL). Optional street map: OpenFreeMap. A licence for this code has not been chosen yet.

## Licence
The code is under the [MIT licence](LICENSE). Map and weather data keep the licences of their sources, listed above.
