# WinterGrid API contract (v1)

Base path `/api/v1`. The machine-readable contract is [openapi.json](openapi.json); a test fails if it is out of date. Regenerate it with `python scripts/export_openapi.py`. Interactive docs run locally at `http://127.0.0.1:8000/api/v1/docs`.

Generate frontend types: `npm run api:types` in `frontend/`.

## Rules for every client
* **Sign-in:** `Authorization: Bearer <access token>`. Production uses the Cognito **access** token (not the ID token). Locally, `POST /dev/token {"user": "dev-coordinator-1"}`; that route does not exist in production.
* **Retries:** send `Idempotency-Key` (8–128 characters, new for each user action) on POST. It is required for `/reservations`. Repeating a key returns the first result; using it for different content gives `IDEMPOTENCY_KEY_REUSED`.
* **Concurrent edits:** PATCH on shelters and requests needs `expected_version` from the last read. On `VERSION_CONFLICT`, reload and ask the user again.
* **Lists:** `{"items": [...], "count": n, "next_cursor": "..."|null}`. Pass `?cursor=` for the next page. A filtered page can be shorter than `limit` while `next_cursor` is set.
* **Times** are UTC ISO 8601. `planned_pickup` and `planned_delivery` follow the plan's start date, which is a past demo date for the default forecast.
* **Jobs:** poll `GET /optimization/jobs/{id}` every 2–5 s until `completed`, `failed` or `cancelled`. `result.plan_id` can be `null` for a reallocation that found no better plan; `result.explanation` says why.
* **Maps:** GeoJSON endpoints return `{"layer", "geojson", "url"}` with exactly one of the last two set. Locally it is `geojson`; plan layers on AWS use `url`, an S3 link valid for 5 minutes.
* **Notifications:** poll every 10–30 s.

## Errors
```json
{"error": {"code": "INSUFFICIENT_STOCK", "message": "DC01 does not have enough blankets", "details": {}, "correlation_id": "…"}}
```
| Status | Codes |
|---|---|
| 400 | `INVALID_CURSOR` |
| 401 | `TOKEN_MISSING`, `TOKEN_EXPIRED`, `TOKEN_INVALID`, `NO_ROLE` |
| 403 | `FORBIDDEN`, `USER_NOT_REGISTERED`, `ROLE_MISMATCH`, `NOT_ELIGIBLE`, `WRONG_CODE`, `CODE_LOCKED` |
| 404 | `NOT_FOUND`, `NO_ACTIVE_PLAN` |
| 409 | `INSUFFICIENT_STOCK`, `VERSION_CONFLICT`, `INVALID_TRANSITION`, `ALREADY_CLAIMED`, `NOT_AVAILABLE`, `SCHEDULE_CONFLICT`, `RESERVATION_EXPIRED`, `PLAN_STALE`, `HYPOTHETICAL_PLAN`, `PLAN_CHANGING`, `PLAN_RESERVATION_FAILED`, `CONFLICT` |
| 413 / 429 | `BODY_TOO_LARGE` (256 KB) / `RATE_LIMITED` |
| 422 | `VALIDATION_ERROR` (with `details.fields`), `UNPROCESSABLE`, `IDEMPOTENCY_KEY_REUSED`, `INVALID_ENGINE_INPUT` |
| 500 / 503 | `INTERNAL_ERROR` / `DEPENDENCY_UNAVAILABLE`, `BUSY_RETRY` (safe to retry with the same key) |

On AWS, API Gateway itself answers 401 and 429 in its own format (`{"message": "…"}`), before the request reaches this API.

## Who may do what
| Role | May do |
|---|---|
| `coordinator` | City-wide data, scenarios, jobs, plans, approvals, reallocation, audit, any centre or shelter |
| `centre_operator` | Own centre: donations, stock, reservations, pickup codes, pickup confirmation |
| `shelter_manager` | Own shelter: capacity, requests, delivery codes, delivery confirmation |
| `volunteer` | Loads they may carry, own deliveries and routes, direct runs to one shelter |

Everyone signed in can read zones, vulnerability, forecasts and the basic lists of centres and shelters. Other people's detailed stock and requests are hidden.

## Suggested screens
* **Live map:** `/overview` (about 35 KB), then `/vulnerability/map`, `/forecasts/map` and `/plans/{id}/routes` on demand.
* **Plan review:** `/plans/{id}` (show `stale_reasons`, `warnings`, `unmet`), `/plans/{id}/comparison`, then approve or reject. Show `hypothetical` clearly; approval then needs `acknowledge_hypothetical: true`.
* **Revision review:** `/reallocation/proposals/{id}` with `changes.counts` and `changes.explanation`.
* **Volunteer:** `/assignments/available` → claim → pickup with code → depart → deliver with code.

## Endpoints

### System
| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | The process is alive |
| GET | `/ready` | The datastore answers |

### Intelligence
| Method | Path | Purpose |
|---|---|---|
| GET | `/zones` | Zones |
| GET | `/zones/{zone_id}` | Zone |
| GET | `/community-points` | Hypothetical distribution points, one per zone |
| GET | `/vulnerability` | Vulnerability |
| GET | `/vulnerability/map` | Vulnerability Map |
| GET | `/vulnerability/{zone_id}` | Vulnerability Zone |
| GET | `/forecasts` | `weather=live` uses the real Open-Meteo forecast; demand history stays synthetic |
| GET | `/forecasts/map` | Forecast Map |
| GET | `/forecasts/history` | Daily synthetic demand and real minimum temperature before the demo date, for a zone or the city |
| GET | `/forecasts/{zone_id}` | Forecast Zone |
| POST | `/forecasts/updates` | Recompute the forecast (live weather or hypothetical scenario) and start reallocation proposals if demand moved by 10% or more |
| GET | `/shortages` | Predicted demand against stock and beds available right now |
| POST | `/scenarios` | Hypothetical what-if |
| GET | `/overview` | Everything the live map needs at start-up in one small payload |

### Account
| Method | Path | Purpose |
|---|---|---|
| GET | `/auth/me` | Identity and role behind the current token |
| GET | `/users/me` | Full profile, including the linked volunteer record |

### Centres
| Method | Path | Purpose |
|---|---|---|
| GET | `/centres` | Centres |
| GET | `/centres/{centre_id}/inventory` | Coordinators and the centre's own operators see the full ledger; everyone else sees free stock only |
| PATCH | `/centres/{centre_id}/inventory` | Adjust |
| POST | `/centres/{centre_id}/donations` | Donate |
| GET | `/centres/{centre_id}/reservations` | Centre Reservations |
| GET | `/centres/{centre_id}/assignments` | Current deliveries leaving this centre, with pickup codes |
| GET | `/centres/{centre_id}/history` | Recent stock changes of this centre, newest first |

### Reservations
| Method | Path | Purpose |
|---|---|---|
| POST | `/reservations` | Atomic: either all items are reserved or none |
| POST | `/reservations/{reservation_id}/cancel` | Cancel Reservation |
| POST | `/demo/sandbox` | Coordinator only: isolated test ledger for the concurrency demo, removed after a day |

### Shelters
| Method | Path | Purpose |
|---|---|---|
| GET | `/shelters` | Shelters |
| GET | `/shelters/{shelter_id}` | Shelter |
| PATCH | `/shelters/{shelter_id}` | Patch Shelter |
| POST | `/shelters/{shelter_id}/requests` | New Request |
| PATCH | `/requests/{request_id}` | A material change starts a reallocation proposal for the affected plan |
| GET | `/requests` | Zone Requests |
| GET | `/shelters/{shelter_id}/deliveries` | Current deliveries to this shelter, with delivery codes |

### Deliveries
| Method | Path | Purpose |
|---|---|---|
| GET | `/volunteers/me/assignments` | My Assignments |
| GET | `/volunteers` | Coordinator only: volunteers without names or home locations |
| GET | `/volunteers/me/routes` | Planned road geometry for the volunteer's own current loads |
| PATCH | `/volunteers/me` | My Status |
| GET | `/assignments/available` | Volunteers see only loads they may carry: suggested to them, or within their own vehicle capacity |
| GET | `/assignments` | By Status |
| POST | `/assignments/{assignment_id}/claim` | Exactly one volunteer can win |
| POST | `/assignments/{assignment_id}/pickup` | Pickup |
| POST | `/assignments/{assignment_id}/depart` | Depart |
| POST | `/assignments/{assignment_id}/deliver` | Deliver |
| POST | `/assignments/{assignment_id}/cancel` | Cancel |
| POST | `/assignments/{assignment_id}/fail` | Goods left the centre but did not arrive: returned to stock or lost |

### Notifications
| Method | Path | Purpose |
|---|---|---|
| GET | `/notifications` | Newest first |
| POST | `/notifications/{notification_id}/read` | Read Notification |

### Audit
| Method | Path | Purpose |
|---|---|---|
| GET | `/audit` | History of one entity, or one day (UTC, default today) |

### Planning
| Method | Path | Purpose |
|---|---|---|
| POST | `/optimization/jobs` | Returns at once |
| GET | `/optimization/jobs` | Own jobs; `scope=all` adds other coordinators and automatic revisions |
| GET | `/optimization/jobs/{job_id}` | Also returns reallocation jobs |
| POST | `/optimization/jobs/{job_id}/cancel` | Cancel Job |
| GET | `/plans` | Plans |
| GET | `/plans/{plan_id}` | Plan with its deliveries, unmet need and reasons |
| POST | `/plans/{plan_id}/approve` | Checks that the plan is still current, then reserves ALL its stock |
| POST | `/plans/{plan_id}/reject` | Reject |
| GET | `/plans/{plan_id}/routes` | GeoJSON of this plan only |
| GET | `/plans/{plan_id}/comparison` | Optimised plan against four simple rules on the same snapshot (plans), or against its parent (reallocations) |
| POST | `/reallocation/jobs` | Reallocate |
| GET | `/reallocation/proposals` | Proposals |
| GET | `/reallocation/proposals/{proposal_id}` | New, cancelled, modified and unchanged deliveries with coverage and distance changes |
| POST | `/reallocation/proposals/{proposal_id}/approve` | Approve Proposal |
| POST | `/reallocation/proposals/{proposal_id}/reject` | Reject Proposal |

### Copilot
| Method | Path | Purpose |
|---|---|---|
| POST | `/copilot/chat` | One question with up to 12 earlier turns and the open page. Returns text, data cards with their origin, tool runs, links and drafts. `mode` is `ai` or `rules` |
| GET | `/copilot/briefing` | Structured briefing for the own role, built by rules, cached for one minute per user |
| GET | `/copilot/capabilities` | Mode, model, tools and suggestions of the own role |
| POST | `/copilot/actions/{action_id}/confirm` | Coordinator only. Starts the stored draft. `ACTION_EXPIRED` after 30 minutes; repeating it returns the same job |

There is no separate preview endpoint: a draft comes complete with `/copilot/chat`.
