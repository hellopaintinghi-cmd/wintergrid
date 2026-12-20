# Part 5 report — backend and AWS infrastructure

All operational data is synthetic, the cold wave is hypothetical, and all measurements come from one Mac.

## What was actually run
| Component | Status |
|---|---|
| API, worker, reservations, plans, deliveries, events, reallocation | **Run locally** against DynamoDB Local 3.3.2, AWS's emulator |
| S3, SNS and EventBridge → SQS code | **Tested against in-process fakes** (moto) |
| Cognito token checks | **Tested with a generated RSA key**, not with a Cognito pool |
| SAM template, IAM, API Gateway, alarms | **Template only**: linted and statically tested |
| Container image | **Not built** (no Docker). Its file list was tested in a read-only folder |
| AWS deployment | **None.** No credentials were available and no AWS account was contacted |

## Results
**Tests:** 296 pass: the 135 from Parts 1–4, unchanged, and 161 new ones.

**Concurrent claims** (`scripts/demo_concurrent_claims.py`): DC01 has 100 blankets and two coordinators request 70 and 50 at the same moment. One gets its blankets, the other HTTP 409. Which one wins varies. 20 repeats with the same key change nothing; 10 parallel cancellations release the stock once. Stress test: 1,875 requests, 60 in parallel, for 1,000 blankets → exactly 1,000 reserved in 82 reservations, no server error, p50 176 ms and p95 541 ms.

**Relief workflow** (`scripts/demo_relief_workflow.py`): all 16 checks pass.

| Severe cold wave, 72 h | Coverage | Worst zone | Critical zone–resource pairs (of 90) |
|---|---|---|---|
| Optimised (`balanced`) | 66.5% | 63.7% | 0 |
| Proportional | 66.5% | 65.3% | 0 |
| First come, first served | 66.5% | 0% | 39 |
| Greedy by vulnerability | 66.5% | 0% | 39 |
| Nearest centre | 43.9% | 0% | 53 |

Stock is the limit, so total coverage ties. The optimiser beats three of the rules on fairness, but the simple proportional rule does as well and is slightly better for the worst zone. [Part 4](part4_report.md) discusses this.

**Timings:** a 72 h plan took 27 s in normal winter; in the cold wave, with four baselines, 105 s. Approval of about 510 loads took 0.6 s in 16–17 transactions. A reallocation proposal appeared within about 1 s of the shelter's change.

| Latency, one client | p50 | p95 | Size |
|---|---|---|---|
| Sign-in check, zones, notifications | 1–2 ms | 2 ms | ≤ 5 KB |
| Stock of a centre | 2 ms | 2 ms | 1 KB |
| Shortages on current stock | 94 ms | 132 ms | 80 KB |
| Map overview | 125 ms | 163 ms | 35 KB |
| Plan with all loads | 41 ms | 80 ms | 639 KB |
| Route layer | 210 ms | 211 ms | 2.6 MB |

Sizes are before compression. AWS will be slower: network, real DynamoDB and cold starts are not included.

## How it works
* **Architecture:** [aws_architecture.md](aws_architecture.md) (diagram, services, costs, security)
* **Schema, access patterns, stock accounting:** [database_design.md](database_design.md)
* **API:** [api_contract.md](api_contract.md)
* **Deployment:** [aws/deployment.md](../aws/deployment.md)

**Reservation.** One transaction changes the ledger under the condition `available >= quantity` and writes the reservation, idempotency key, audit entry and event. Either all of it happens or none. Expired reservations are released by a conditional transaction run by a sweeper, and checked again at pickup.

**Plan approval.** A 510-load plan exceeds DynamoDB's 100 writes per transaction. It is split per centre into batches of up to 45 loads:

`pending_approval → reserving → approved`, or on any conflict `compensating → failed`.

Loads cannot be claimed until every batch has succeeded. Tests stop the process between batches, before activation and during compensation; recovery finishes or undoes the plan each time. Approval is refused if stock or shelter need changed materially or the plan is older than 24 h.

**Deliveries.** `available → claimed → pickup_confirmed → in_transit → delivered`. Pickup and delivery need a six-digit code held by the other side, or staff confirmation. After five wrong codes only staff can confirm. A volunteer's cancellation returns the load to the pool with its stock still reserved.

**Requests and forecasts** stay separate. A shelter's verified need is its request. Elsewhere the forecast applies, less shelter requests in that zone. `demand_source` lets the coordinator use both (default), requests only or forecasts only.

**Reallocation.** Triggers: changed shelter need, donation while need is unmet, loss of promised stock, volunteer dropping out, expired reservation, road closure, changed forecast. The Part 4 replanner received optional arguments so it can start from recorded delivery states; its defaults are unchanged. Started and finished deliveries are never touched, and nothing changes until a coordinator approves.

**Authentication.** Development sign-in uses a random secret in `.local/` and the same checks as production. The settings refuse to start it in production or on Lambda.

## Added beyond the requested endpoints
`/overview`, `/forecasts/updates`, job cancellation and list, depart and fail for deliveries, proposal detail and rejection, centre and shelter delivery lists, own routes, volunteer availability. `aws/iam/` and `aws/events/` were not created because policies and rules are part of the one template.

## Limitations
1. **No proof on AWS.** IAM, stream filters, cold starts and quotas need a real deployment.
2. DynamoDB Local runs transactions one after another and never reports `TransactionConflict`. The retry for it is tested only with a stub, so contention behaviour on AWS will differ.
3. **Cloud scale is untested.** The design fits one city; see the partition note in the database design.
4. The default forecast belongs to a past demo date (January 2026). Such plans use a demo clock: "now" is the latest pickup that has started. Plans from live weather use real time. Live forecasts use the weaker models without demand history.
5. Reallocation keeps open loads where possible. A shelter that raises its need when stock is exhausted may therefore get "no better plan found" instead of stock taken from others.
6. If stock of a cancelled load was taken by someone else while a failing revision is being undone, that load cannot be restored. The plan then lists it under `unrestored` and coordinators are notified.
7. E-mail goes to one operational address, not to individual users. There is no push or SMS.
8. The audit trail cannot be changed through the API, but a person with AWS administrator rights could alter it.
9. `/shortages` and `/overview` read all operational records per call. Cache them before supporting many simultaneous dashboards.
10. Scores and forecasts come from synthetic demand. They must not decide who receives help.

## Manual steps that remain
AWS account and budget alert, credentials, Docker, `sam build` and `sam deploy`, user invitations and links, e-mail confirmation, the production frontend origin, and the verification in [aws/deployment.md](../aws/deployment.md).

## Ready for Part 6
The frontend can be built now against `python scripts/start_backend.py` and [openapi.json](openapi.json). Switching to AWS changes the base URL and the sign-in.
