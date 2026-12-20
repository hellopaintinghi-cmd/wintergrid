# Three-minute demo

## Before
1. Local: `python scripts/start_backend.py --fresh`, then `python scripts/prepare_demo.py` (about 4 minutes). On AWS: `deploy_aws.py reset`, then `demo`.
2. Open the website, sign in as NGO coordinator, start **Guided demo**.
3. Open a second browser window for questions. Keep the screenshots in `docs/screenshots` as a fallback.

**Stored** = calculated earlier and labelled with its age. **Live** = calculated during the demo. Say which one it is.

| Time | Screen | Say | |
|---|---|---|---|
| 0:00 | Landing page | "When a cold wave hits, help often goes to whoever asks first. Warmth shouldn't be a matter of luck." | |
| 0:15 | Command centre | "This is Prayagraj in 30 demonstration zones. Weather and roads are real. Stock, shelters and demand are synthetic." | Live |
| 0:30 | Digital twin, zone Z12 | "WinterGrid shows which zones are vulnerable, what is missing and why." | Live |
| 0:45 | Scenario simulator, severe cold wave | "Six degrees colder. The models recalculate need and shortages now." | Live |
| 1:05 | Severe plan, comparison | "There is not enough for everyone. First come, first served meets about the same total but leaves a zone with nothing. Our plan gives every zone more than 60%. Proportional sharing is as fair, and we show that too." | Stored |
| 1:30 | Same plan, two maps | "Left, what nearby stock can reach. Right, the plan." | Stored |
| 1:40 | Plan for today's need, approve | "A person decides. Only now is stock reserved." | Live |
| 1:50 | Routes on the map | "Volunteers get routes on real roads. Times are estimates, not live traffic." | Stored |
| 2:00 | Stock safety | "Two teams ask for 70 and 50 of 100 blankets at once. One succeeds. Nothing is promised twice." | Live |
| 2:15 | Shelters: add 60 blankets, then Plan changes | "A need changes. WinterGrid proposes a revision and leaves loads on the road alone." | Live |
| 2:35 | Assistant: "Where is the greatest shortage?" | "It explains with sources and cannot approve anything." With fixed rules, add: "This answer comes from rules, not from a language model." | Live |
| 2:50 | Architecture image | "DynamoDB transactions keep the stock safe, queues run the optimiser, and there are no servers to manage." Before deployment, add: "Today it runs locally; the AWS template is ready." | |

## If something fails
- The revision is not ready: go on and return to **Plan changes** later. It can also say that no better plan exists.
- No internet: the map works without the street background.
- Something looks wrong: run the reset and show the screenshots meanwhile.
