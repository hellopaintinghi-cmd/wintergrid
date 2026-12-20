# Part 6 report: web application and digital twin

All people, stock, requests and deliveries are synthetic. Plans and simulations are calculations, not delivered relief. Nothing is deployed to AWS.

## Architecture
The browser application talks only to the Part 5 API. React Query holds server data, Zustand holds view preferences, and types are generated from `docs/openapi.json`. When a session starts or ends, all cached data is removed. The navigation list also guards the routes, so a page outside a role sends no request; the backend still checks everything.

| Choice | Reason |
|---|---|
| MapLibre with local GeoJSON (about 120 KB) | The map works without internet or API keys. A street map (OpenFreeMap) is optional |
| Generated API types | A changed backend field becomes a compile error |
| Pages and the map library loaded on demand | The landing page does not download the map or charts |
| Native `<dialog>` | Focus handling and Escape come from the browser |

## Routes
| Route | Roles | Content |
|---|---|---|
| `/`, `/login` | all | Product page, sign-in |
| `/app/overview` | coordinator | Command centre |
| `/app/digital-twin` | coordinator | Map with six zone colourings, sites, routes, zone details |
| `/app/forecasts` | coordinator | History, forecast, range, reasons, shortages |
| `/app/simulator` | coordinator | Weather, stock and bed scenarios |
| `/app/optimization`, `/app/plans`, `/app/plans/:id` | coordinator | Create, compare, approve, reject |
| `/app/reallocation` | coordinator | Review of plan changes |
| `/app/donations` | coordinator, centre operator | Stock, donations, handover |
| `/app/shelters` | coordinator, shelter manager | Requests, occupancy, deliveries |
| `/app/assignments` | coordinator, volunteer | All loads, or the volunteer's own work |
| `/app/volunteers`, `/app/audit`, `/app/concurrency` | coordinator | Volunteers, audit trail, stock safety demo |
| `/app/notifications` | all | Own notifications |

## API integration
Every workflow uses real endpoints. A write carries an idempotency key that is reused only if the same action is repeated after a lost connection. No write is repeated automatically, and success appears only after the server confirms. Errors 401, 403, 409, 422, 5xx and a lost connection each have their own message.

Small backend additions, each with a regression test:
* `/forecasts/history`, `/community-points`, `/centres/{id}/history`, `/volunteers`, `/demo/sandbox`
* scenarios accept extra stock; `/optimization/jobs?scope=all`
* shelters are told whether a revised plan was requested
* the API's list of strategies now matches the optimiser (two names were wrong before)

## Measured results
Prepared demo proposals, made through the API on the development Mac:

| Plan | Need met | Worst zone | Time |
|---|---|---|---|
| Current need, 72 h | 100% | 100% | 69 s |
| Severe cold wave (−6 °C, 5 days, wind +8 km/h) | 66.3% | 64.5% | 141 s |

In the severe case, **proportional shares serve the worst zone slightly better** (65.1%), and first come, first served meets the same total need but leaves a zone with nothing. The comparison page says so. The solver hit its time limit, so this plan is labelled "Good, not proven best".

The severe scenario itself took 0.8 s: blankets on day 3 rise from 4,287 to 8,139 (+90%).

**Stock safety demo:** two simultaneous claims for 70 and 50 of 100 blankets go through the normal reservation endpoint against an isolated test stock. In every run one was reserved and the other refused with 409. Which one wins varies. Operational stock was identical before and after.

## Tests
| Check | Result |
|---|---|
| Backend, full suite | 305 passed (296 before Part 6) |
| Frontend unit and component tests | 22 passed |
| Browser tests, production bundle, real backend, Chrome | 17 passed |
| Lint, type check, production build | clean |
| `npm audit` | 0 known vulnerabilities |
| Search for AWS keys, private keys and the development secret in the bundle | none found |

The browser tests follow one operation: plan, approval, claim, wrong code, handover, delivery, changed request, version conflict, revision and its approval. They run under the same Content-Security-Policy as the hosted site. One response is simulated, the "another volunteer was faster" 409; the real server's refusal of a second claim is checked separately. Lost connections and the missing street map are also forced.

Every page was checked for sideways overflow at 390 × 844, and screenshots were inspected by eye on desktop and phone sizes.

Download size (gzip): start page 205 KB of JavaScript, map 272 KB plus a worker, charts 132 KB.

## Screenshots
| | |
|---|---|
| ![](screenshots/01-landing.png) | ![](screenshots/02-command-centre.png) |
| ![](screenshots/03-digital-twin.png) | ![](screenshots/04-forecasts.png) |
| ![](screenshots/05-simulator.png) | ![](screenshots/06-plan.png) |
| ![](screenshots/07-reallocation.png) | ![](screenshots/08-centre.png) |
| ![](screenshots/09-shelter.png) | ![](screenshots/13-stock-safety.png) |

Phone: [available loads](screenshots/10-volunteer-available.png), [claimed](screenshots/11-volunteer-claimed.png), [in transit](screenshots/12-volunteer-transit.png), [landing](screenshots/14-landing-mobile.png), [command centre](screenshots/15-command-centre-mobile.png).

## Start and deployment
Commands: [root README](../README.md). AWS: [aws/deployment.md](../aws/deployment.md), section 7. Moving from local to AWS changes environment variables, not code.

## Limitations
* **Cognito sign-in has not run against a real user pool.** The code type-checks against the library and the form renders; sign-in, MFA and token refresh need a deployed stack.
* Amplify configuration is untested on AWS. Only the security policy was tested, locally.
* Tested in Chrome only. No screen-reader session and no automated accessibility audit were done.
* Zones are a demonstration grid, not official wards. Routes are planned roads, not live traffic or navigation.
* The app polls for updates; changes can take up to 30 seconds to appear on another screen.
* The simulator cannot change the number of volunteers, because the backend does not support it.
* Before an approval, the shortage layers ignore the plan; after it, reserved stock is not counted, so shortages look higher than the plan's result. The interface explains this.
* Access tokens are kept in `sessionStorage`. The security policy limits, but does not remove, the risk from injected scripts.
