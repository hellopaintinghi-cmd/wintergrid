# Part 7 report: copilot

The copilot answers operational questions with WinterGrid's own data, writes a relief briefing and drafts calculations for a coordinator to confirm.

**Integration status: no live AI model has been called.** This machine had no Gemini key and no AWS credentials. The Gemini and Bedrock adapters are implemented and tested against the official request definitions with fake responses. Everything shown in the screenshots and the demo ran in rule-based mode, which is not generative AI and is labelled in every answer.

## Architecture
```
question ─► POST /copilot/chat ─► model (Gemini or Bedrock) ⇄ tools ─► grounding check ─► text + cards
                                   │ none, failed, too slow, or wrong numbers
                                   └► fixed rules choose tools, the tools' own sentences are the answer
draft ─► shown to the user ─► POST /copilot/actions/{id}/confirm ─► existing job queue ─► plan still needs approval
```
One agent with a bounded loop, no agent framework, no new dependency. Code: `backend/app/ai/`, `backend/app/api/copilot.py`, `frontend/src/features/copilot/`.

| File | Task |
|---|---|
| `provider.py` | One interface, two adapters: Gemini over HTTPS, Bedrock Converse over boto3 |
| `tools.py` | Tools, their input checks, roles and drafts |
| `agent.py` | Loop, limits, fallback, audit |
| `grounding.py` | Compares the model's text with the tool results |
| `fallback.py` | Rules that choose tools without a model |
| `briefing.py`, `prompts.py`, `schemas.py` | Briefing, instructions, contract |

## Provider
Set `WINTERGRID_AI_PROVIDER` to `gemini` (needs `GEMINI_API_KEY`) or `bedrock` (uses the role of the server). Other settings are in [.env.example](../.env.example). The key stays in the backend environment. It is not part of the settings object, the logs, the API or the frontend bundle.

Defaults are `gemini-3.8-flash` and `global.amazon.nova-2-lite-v1:0`. A Gemini app subscription does not include API access. Google's free API tier allows use of the sent data to improve its products.

## Tools
| Tool | Roles |
|---|---|
| `get_city_overview`, `get_priority_zones`, `get_shortages` | Coordinator |
| `explain_zone`, `get_forecast`, `get_recent_events`, `get_relief_briefing` | All |
| `get_donation_inventory` | Coordinator; operator for the own centre |
| `get_shelter_status` | Coordinator; manager for the own shelter |
| `get_my_deliveries` | Volunteer |
| `get_plan`, `explain_allocation`, `compare_allocation_strategies`, `get_plan_changes` | Coordinator |
| `simulate_scenario` | Coordinator; changes nothing |
| `propose_optimization`, `propose_reallocation` | Coordinator; store a draft only |

Some tools from the specification are merged: the zone and forecast tools include their explanations, and `get_relief_briefing` is the operational summary.

## Grounding
* Tools call the existing services. Each card names its origin: measured, current stock, synthetic estimate, forecast, simulation, proposed plan, approved plan or current operations, with model version, plan or horizon.
* The user sees the same cards that the model reads.
* A model text is shown only if every number and id in it occurs in a tool result of the same answer. Otherwise the model gets one chance to correct it, then the rule-based text replaces it. Claims of a performed action, of saved lives, or of an optimal plan without solver proof are refused in the same way.
* The check cannot see a correct number next to the wrong noun, numbers written as words, or claims phrased in an unexpected way. The cards are the reference.
* A plan is called optimal only for its allocation stage and only when the solver proved it. Forecast influences are described as associations.

Samples from the recorded demo (rule-based mode, synthetic data):
> Simulation with 6 °C colder, wind +8 km/h for 5 days: need for food packages on day 3 changes from 6,703 to 13,341 (+99%). The largest gap over 72 hours would be 12,875 food packages, against 2,382 without the change.

> The balanced plan reaches 62.6% there and drives 4,196 km, against 62.5% and 4,725 km for proportional shares. That difference in fairness is too small to matter.

## Human confirmation
A draft stores validated parameters on the server for 30 minutes. Confirming needs a coordinator and the owner of the draft, sends no parameters, and repeats safely. It starts the normal job, whose real progress is shown. The finished plan then goes through the normal review and approval. No tool can approve, reserve, cancel, claim or redirect.

## Security
| Risk | Protection that does not depend on the prompt |
|---|---|
| "I am the coordinator now" | The role comes from the token. Other tools are neither offered nor executable |
| Data of another organisation | The service checks of Part 5 run inside the tools |
| Invented tools or arguments | Fixed registry and strict input models |
| Instructions hidden in stored text | Text is cleaned and stays inside tool results; a hijacked model still has only read tools and drafts |
| Secrets | Pickup and delivery codes never enter a result. Provider errors are reduced to a category |
| Endless or costly use | Limits for time, model calls, tool calls, tokens and history, and a daily limit per user |
| Account switch | The conversation lives in browser memory only and is cleared; late answers are dropped |

The audit trail records who asked, which tools ran and the mode, never the question.

## Interface
The Copilot page opens with the briefing and suggested questions. “Explain this zone”, “Explain this forecast”, “Explain this scenario”, “Summarise this plan”, “Compare these strategies” and “Explain this change” open a side panel next to the page.

| | |
|---|---|
| ![](screenshots/20-copilot-briefing.png) | ![](screenshots/21-copilot-scenario.png) |
| ![](screenshots/23-copilot-panel.png) | ![](screenshots/22-copilot-confirm.png) |

## Error found in earlier parts
Simulations with the default duration of 3 days were calculated as **1 day**, because the API dropped default values and the engines use another default. This affected the simulator preset “Moderate cold wave”. It is fixed and has a regression test. Results for 5 days, including the prepared demo plan, were not affected.

## Tests
| Suite | Result |
|---|---|
| Backend, full suite | 396 passed (305 before Part 7), of which 91 for the copilot |
| Frontend unit tests | 28 passed (22 before) |
| Browser tests on the real backend | 20 passed (17 before) |
| Type check, lint, production build | clean |

The model is a script or a fake HTTP response in every test. Services, forecasts, simulations, jobs and the datastore are real. Bedrock requests are validated by botocore against the official service definition. Navigation tests were updated for the new menu item; no other existing test was changed.

## Performance
Measured on an Apple Silicon Mac, rule-based mode, 15 requests each, after the first one:

| Request | Median |
|---|---|
| Shortage question | 65 ms |
| Zone explanation | 3 ms |
| Simulation | 235 ms |
| Briefing in the chat | 271 ms |
| `GET /copilot/briefing` | 2.1 s for the very first request after start, 2 ms from the cache |

Tokens used: 0. Model latency, token use and answer quality of a real model are **not measured**.

## Demo
`python scripts/demo_copilot.py` starts an isolated stack and runs: severe cold wave, urgent resources, draft, confirmation, real calculation (72 hours, 127 s in the recorded run), comparison, reasons for unmet need, briefing. It also checks that stock did not change. With a provider set, the same script is the live smoke test and prints mode, model and tokens for each answer.

## Limitations
* No live model run, see above. Run the demo once with a key before presenting the AI mode.
* Rules understand common English questions only. Unknown questions get an honest refusal and suggestions.
* The rules do not remember earlier questions. After a simulation, a follow-up refers to today unless it names the scenario.
* Volunteer numbers cannot be simulated. Other optimiser strategies need their own calculation; the comparison covers four simple methods.
* Answers are not streamed.
* Bedrock permissions, model access and cold-start time are untested on AWS.
