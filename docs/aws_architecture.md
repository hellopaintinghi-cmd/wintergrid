# AWS architecture

> **Status: deployed** as `wintergrid-dev` in Mumbai on 20 December 2026, with synthetic data. This describes [aws/template.yaml](../aws/template.yaml). Measurements are in [evaluation results](submission/evaluation_results.md).

```mermaid
flowchart TB
  subgraph data [Data and models]
    W[Open-Meteo weather<br/>real, reanalysis + forecast]
    O[OpenStreetMap roads<br/>real]
    SY[Population, stock, shelters,<br/>volunteers, demand<br/>estimated / synthetic]
    V[Vulnerability index]
    F[Demand forecast<br/>XGBoost, P10 to P90]
    OPT[Fair allocation + routes<br/>OR-Tools]
    W --> V & F
    SY --> V & F
    F --> OPT
    V --> OPT
    O --> OPT
  end
  subgraph web [Website]
    U[React, MapLibre<br/>Amplify Hosting]
  end
  subgraph aws [AWS backend, one SAM template]
    COG[Cognito<br/>sign-in, 4 roles]
    GW[API Gateway<br/>JWT check, throttling]
    API[Lambda API<br/>FastAPI]
    DB[(DynamoDB<br/>stock, plans, audit)]
    S3[(S3<br/>plan maps)]
    PUB[Lambda publisher]
    EB[EventBridge]
    Q1[SQS events]
    Q2[SQS jobs]
    EV[Lambda events]
    JOB[Lambda optimiser]
    SW[Lambda sweeper<br/>every 2 min]
    DLQ[SQS dead letters]
    CW[CloudWatch alarms]
    SNS[SNS e-mail]
  end
  AI[Amazon Bedrock or Gemini]
  U -->|sign in| COG
  U -->|access token| GW --> API
  API -->|transactions| DB
  API -->|signed links| S3
  DB -->|stream| PUB --> EB
  EB --> Q1 --> EV --> DB
  EB --> Q2 --> JOB --> DB
  JOB --> S3
  OPT -.same code in the image.-> JOB
  Q1 & Q2 -.after 5 tries.-> DLQ -.-> CW -.-> SNS
  SW --> DB
  API -.optional.-> AI
  classDef real fill:#e6f0fb,stroke:#1f4e79,color:#10263b
  classDef opt fill:#fff,stroke:#7a8794,stroke-dasharray:5 4,color:#3d4a57
  class W,O,SY,V,F,OPT,U,COG,GW,API,DB,S3,PUB,EB,Q1,Q2,EV,JOB,SW,DLQ,CW real
  class AI,SNS opt
```
Solid boxes are in the template or the website. Dashed boxes are optional. **None of it is deployed yet.** Image: [architecture.png](diagrams/architecture.png). More: [atomic reservation](diagrams/reservation.png), [replanning](diagrams/replanning.png).

| Service | Why it is here | Local counterpart |
|---|---|---|
| API Gateway (HTTP API) | Public entry, JWT check, throttling, CORS | uvicorn, in-process limits |
| Lambda (one container image, 5 functions) | Idle most of the time; scales for bursts | API process and worker process |
| DynamoDB | Transactions and conditional writes for stock | DynamoDB Local (AWS's emulator) |
| S3 | Plans and GeoJSON exceed the 400 KB item limit and would strain the 6 MB Lambda response limit | folder |
| Cognito | Accounts, passwords, MFA, signed tokens | development token issuer |
| EventBridge | Routes events by type; new consumers need no code change | direct call |
| SQS | Retries, back-pressure, dead letters, long jobs | polling loop |
| SNS | Optional e-mail for four important events and alarms | off |
| CloudWatch | Logs with retention, two alarms | console |

**Step Functions is not used.** Approval needs under one second in a few transactions, and its progress is already stored with the plan, so the sweeper can resume it. A state machine would add a second source of truth.

## Reliability
* **No lost events:** an event is written in the same transaction as its change (outbox). The stream publishes it; if that fails, it stays in the pending index and the sweeper sends it again.
* **No double effects:** queues deliver at least once. Notifications and jobs have identifiers derived from the event, state changes are conditional, and processed events are marked.
* **Failures:** after 5 attempts a message goes to the dead-letter queue, which raises an alarm. Jobs run at most 3 times under a lease.
* **Job queue timing:** function 900 s < lease 920 s < visibility 960 s. AWS recommends a visibility timeout of 6 × the function timeout for queues in general. Here that would delay recovery by 90 minutes; the lease already prevents a second run.

* **Slow first start:** a new API Lambda needs 5 to 30 s or more to load the models. Loading runs in the background and continues across requests; a request waits 20 s at most, then gets a 503 to repeat. A timer keeps four Lambdas loaded.

## Why a container
The functions run on arm64, for which every pinned package has a wheel (179 MB to download). The unpacked size was measured for Linux x86-64: 567 MB of unpacked Python packages (scipy 112, pyogrio 106, OR-Tools 82) and 81 MB of code, models and data. Lambda allows 250 MB for zip packages and 10 GB for images. The built arm64 image has 1.9 GB. Peak memory of a 24-hour plan was 556 MB on the development Mac. The optimiser still gets 3,008 MB because Lambda assigns CPU in proportion to memory.

## Security
* Access tokens are checked by API Gateway and again by the API: signature, issuer, expiry, client and token type. The role must match the user's record in the database, and organisation rules come only from that record.
* Nobody can sign up alone; the NGO invites users.
* Policies name exact actions on exact resources. No function can scan, delete items or administer the table.
* Private bucket, TLS only, encryption at rest everywhere, no secrets in the template.

## Cost
Everything is billed by use, with no servers, NAT gateway, paid KMS key or provisioned capacity. `python scripts/deploy_aws.py costs` prints list prices for Mumbai and what drives the bill. At those prices one 72-hour plan costs at most about $0.035, because a job ends after 15 minutes. Keeping four Lambdas loaded costs about $0.46 a month. This is a calculation, not a measured bill. With `AlertEmail`, the template adds a monthly budget warning, which does not stop charges.
