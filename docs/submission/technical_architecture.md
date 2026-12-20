# Technical architecture

## System
![System](../diagrams/architecture.png)

Solid boxes are in the AWS template or the website; dashed boxes are optional. The template is deployed in Mumbai; the dashed parts are not used. Locally, DynamoDB Local replaces DynamoDB, and one worker process replaces the queues and functions. The business code is the same.

| Layer | Content |
|---|---|
| Intelligence | Vulnerability index, XGBoost forecasts with calibrated ranges, scenarios |
| Decision | OR-Tools allocation (four strategies), routes with capacity, shifts and opening hours, independent plan checker |
| Operations | FastAPI, atomic stock ledger, approval, deliveries, events, audit |
| Interface | React, MapLibre, pages per role, usable on a phone |
| Assistant | Model or fixed rules, 17 tools, check of numbers, confirmation by a person |

## Atomic reservation
![Reservation](../diagrams/reservation.png)

Either team can win, depending on which transaction commits first.

## Event-driven replanning
![Replanning](../diagrams/replanning.png)

## Failure behaviour
| Failure | Result | Tested |
|---|---|---|
| Same request or event twice | One effect | Yes |
| Worker dies during a job | Another worker takes over; after the limit the job fails with a clear message | Yes |
| Event cannot be published | Stays stored, sent again by the sweeper | Yes |
| Reservation not used | Expires, stock returns | Yes |
| Weather service down | Cache, then a labelled offline scenario | Yes |
| AI model fails or is slow | Answer by fixed rules, labelled | Yes, with simulated failures |
| Street map not reachable | Local map continues to work | Yes |

Sources of the diagrams: [docs/diagrams](../diagrams). More: [AWS architecture](../aws_architecture.md), [database](../database_design.md).
