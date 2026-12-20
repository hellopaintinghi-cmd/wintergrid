# WinterGrid frontend

React, TypeScript and Vite. It shows only what the WinterGrid API returns; there is no mock mode.

## Start
Node 22 or newer. Start the backend first (see the [root README](../README.md)).
```bash
npm install
```
```bash
npm run dev
```
Open http://127.0.0.1:5173. `/api` is forwarded to http://127.0.0.1:8000; set `WINTERGRID_API` for another address.

Create the two proposals used by the guided demo (about 3.5 minutes, once per database; run in the project root):
```bash
python scripts/prepare_demo.py
```

## Commands
| Command | Purpose |
|---|---|
| `npm run lint`, `npm run typecheck`, `npm test` | Static checks and unit tests |
| `npm run build`, `npm run preview` | Production bundle in `dist/`, local preview |
| `npm run e2e` | Browser tests (needs Google Chrome). Starts its own in-memory backend and never touches your data. `E2E_SHOTS=<folder>` saves screenshots |
| `npm run api:types` | Regenerate `src/types/openapi.d.ts` from `docs/openapi.json` |
| `python scripts/build_frontend_geo.py` (root) | Regenerate the small map files in `public/geo` |

## Configuration
See [.env.example](.env.example). All `VITE_` values are public. A development server uses demo accounts; a production build uses Cognito unless `VITE_AUTH_MODE=dev` is set. Demo sign-in needs a backend route that does not exist in production, so this setting cannot open a production backend.

## Structure
```
src/api        HTTP client, React Query hooks, the one hook for writes
src/auth       session, Cognito
src/components shared UI, charts, map, layout and navigation (which also guards the routes)
src/features   parts used by several pages (twin, planning, operations, guide, ...)
src/pages      one file per route, loaded on demand
src/store      view preferences and toasts only
tests, e2e     Vitest and Playwright
```

## Rules to keep
* Send every write through `useWrite`. It adds the idempotency key, repeats nothing by itself and shows success only after the server confirms.
* Hiding a page is a convenience. The backend checks every request.
* Label simulated and synthetic values with `Provenance`.

Deployment: [aws/deployment.md](../aws/deployment.md), section 7.
