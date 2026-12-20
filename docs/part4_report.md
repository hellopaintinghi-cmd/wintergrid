# Part 4 report — Resource allocation, logistics and route optimisation

**Scope.** Stock, shelters, volunteers and demand are synthetic. The 30 community distribution points are hypothetical. Roads are real OpenStreetMap data; travel times are assumed, not live traffic. All results describe a simulation, not humanitarian impact. Every output is a proposal that a person must approve.

## 1. Main findings
1. **Is the geographic imbalance from Part 3 resolved? Yes, in the simulation, but not only by the optimiser.** Part 3 showed 20 critical zone–resource pairs (blankets in Z05, Z06, Z10, Z11, Z12, Z18, Z24) because it split stock within 5 km. City-wide stock was sufficient. Once goods may travel farther by road, all 20 gaps close. First-come-first-served, proportional and greedy-by-WVI close them too; only "nearest centre only" does not (40 critical pairs).
2. **The optimiser matters when supplies are short.** All city-wide methods then deliver about the same total, because stock is the limit. They differ in who goes without.
3. **Proportional sharing is a strong baseline.** It matches `balanced` on critical gaps (zero) in every scenario, and its worst-served zone is usually *better* off. Against it, `balanced` gains mainly in distance: −11.0% (P90 demand), −3.7% (cold wave), −3.6% (30% less stock), −2.9% (normal).
4. **`equity_first` protects the worst-served zone best**, at a distance similar to `balanced`.
5. **`max_coverage` and `vulnerability_priority` can leave whole zones without supplies** in a shortage. Such plans carry a warning. `balanced` is the default.

## 2. Formulation
**Destinations.** Each shelter has its own verified request. The rest of a zone's demand goes to one community point, so nothing is counted twice. Need is the sum of *daily* forecasts over the window; beds use the peak night.

**Variables.** Whole items x[centre, destination, resource]; coverage segments y; minimum zone coverage t per resource.

**Allocation constraints.** Stock minus reservations minus a 5% emergency reserve; outstanding need; storage; road access (legs up to 90 min); fleet capacity-minutes.

**Objectives, solved in order**
| Stage | Purpose |
|---|---|
| 1 | raise the minimum zone coverage (`equity_first` fully, `balanced` to 65%, others skip) |
| 2 | maximise weighted coverage; the first 60% of a need counts 1.0, the next 25% 0.7, the rest 0.5 |
| 3 | minimise load × road km without giving up stages 1–2 |
| 4 | with each destination's totals fixed, re-solve which centre serves whom as an exact min-cost flow |

Stage 4 was added after stage 3 stopped at its node limit with a poor solution on P90 demand. It cut transport effort from 356,668 to 209,665 load-unit·km (lower bound 209,530) and the routed distance from 7,233 to 4,455 km.

**Policies.** `max_coverage` ignores vulnerability. `vulnerability_priority` weights WVI strongly and verified requests moderately. `equity_first` and `balanced` are described above; `balanced` also weights WVI and verified requests lightly. Scores change order and weight, never eligibility.

## 3. Road network
| | |
|---|---|
| Nodes / directed edges | 64,159 / 136,206 |
| OSM ways used / excluded (no access) | 11,923 / 19 |
| Components | 420 strongly, 47 weakly connected; the largest strong one holds 98.9% of nodes |
| Directed length | 4,098.7 km |
| Matrix | 212 × 212 (12 centres, 50 destinations, 150 volunteers), all pairs connected |

One-way and access tags are respected. Ways join only where they share a coordinate, so a flyover does not connect to the road below. Facilities snap to the main component; 7 are more than 400 m from a mapped road (DC11: 1,316 m). Beyond 1,500 m a site is unroutable and reported, never joined by a straight line. Paths are Dijkstra by travel time and match NetworkX.

## 4. Volunteers and routing
* Only `available` volunteers are used: 61 of 81 are eligible in this window. The 44 already assigned are left alone.
* Volunteers without a vehicle may drive an idle centre vehicle within 8 km. This is an assumption, and their commute is not modelled.
* Lanes are packed into loads of up to 120 units. Each day is one OR-Tools pickup-and-delivery problem with capacity, precedence, opening hours, shifts, 8 h per day, weekly hours and daily km limits. Unserved loads move to later days, then to a second pass. A deterministic greedy router is the fallback.
* `verify_plan` re-checks every hard constraint independently. A plan that fails raises an error and is not returned.

**Status labels.** "Optimal" refers to the allocation model only, within 0.5% on distance. Routes are heuristic. The combined plan is **not** proven globally optimal.

## 5. Main plan (normal winter, 72 h, `balanced`)
Plan `PLAN-090106d6a71b`:
| | |
|---|---|
| Need / allocated / unmet | 41,590 / 41,590 / 0 items (12,677 blankets, 20,180 food, 8,733 clothing) |
| Critical zone–resource pairs | 20 before (Part 3 view) → 0 |
| Minimum zone coverage | 100% |
| Assignments / routes / volunteers | 392 / 54 / 32 |
| Road distance / duty time | 3,067 km / 221 h |
| Mean peak vehicle load / stock used | 88% / 75% |
| Workload | mean 6.9 h, maximum 14.7 h over three days |
| Beds | 1,783 of 1,783 people placed (peak night) |

Work is concentrated on large vehicles. Days over 5 h are penalised, but an even split is not enforced.

## 6. Comparison
The requested "geographic supply imbalance" scenario is the normal winter itself: city-wide blanket stock is sufficient, while the Part 3 view shows seven critical zones.

Every method uses the same snapshot, fleet, matrix, packing and router. "Worst" is the coverage of the worst-served zone; "critical" counts zone–resource pairs below 60% (of 90).

**Normal winter**
| Method | Met | Worst | Critical | km |
|---|---|---|---|---|
| First come, first served | 100% | 100% | 0 | 3,199 |
| Nearest centre only | 62% | 0% | 40 | 557 |
| Proportional | 100% | 100% | 0 | 3,160 |
| Greedy by WVI | 100% | 100% | 0 | 3,029 |
| Maximum coverage | 100% | 100% | 0 | 2,972 |
| Vulnerability priority | 100% | 100% | 0 | 2,921 |
| Equity first | 100% | 100% | 0 | 2,972 |
| **Balanced** | 100% | 100% | 0 | 3,067 |

Here `balanced` drives 1.3% *more* than greedy-by-WVI. Differences this small are within the noise of the routing heuristic.

**Planned on P90 demand**
| Method | Met | Worst | Critical | km |
|---|---|---|---|---|
| First come, first served | 76% | 0% | 28 | 4,661 |
| Nearest centre only | 47% | 0% | 49 | 663 |
| Proportional | 76% | 75% | 0 | 5,008 |
| Greedy by WVI | 76% | 0% | 30 | 4,869 |
| Maximum coverage | 76% | 0% | 32 | 2,739 |
| Vulnerability priority | 76% | 0% | 12 | 4,547 |
| Equity first | 76% | 75% | 0 | 4,521 |
| **Balanced** | 76% | 65% | 0 | 4,455 |

**Severe cold wave (hypothetical: −6 °C, 5 days, +8 km/h wind)**
| Method | Met | Worst | Critical | km |
|---|---|---|---|---|
| First come, first served | 66% | 0% | 39 | 4,529 |
| Nearest centre only | 44% | 0% | 54 | 707 |
| Proportional | 66% | 65% | 0 | 4,639 |
| Greedy by WVI | 66% | 0% | 40 | 4,893 |
| Maximum coverage | 66% | 0% | 44 | 2,289 |
| Vulnerability priority | 66% | 0% | 29 | 4,397 |
| Equity first | 66% | 65% | 0 | 4,356 |
| **Balanced** | 66% | 65% | 0 | 4,466 |

Need is 83,851 items, 55,569 are delivered and 28,282 stay unmet, all because available stock is used up. Only 1,820 of 3,653 people needing a bed can be placed.

**30% less stock (hypothetical).** `balanced` meets 94% with no critical pair; its worst zone is at 84% (equity first 92%, proportional 92%).

"Nearest centre only" looks short on distance because it delivers far less. Greedy-by-WVI has 4–5% lower *vulnerability-weighted* unmet need than `balanced` in shortages, but reaches this by leaving some zones with nothing.

Full tables: `scenario_results.csv`, `baseline_comparison.csv`, `fairness_metrics.csv`, `optimization_metrics.json`.

## 7. Uncertainty
Plans were scored against other demand levels and 500 simulated draws. The draws assume a correlation of 0.5 between zones; they are stress tests, not calibrated probabilities.
| `balanced` planned on | expected demand | P90 demand | +25% | simulated mean |
|---|---|---|---|---|
| expected | 100% | 57% | 80% | 82% |
| P90 (conservative) | 100% | 76% | 96% | 92% |

Planning conservatively is safer, but costs 4,455 instead of 3,067 km and uses all stock except the reserve.

## 8. Replanning
Events are simulated at noon on day 1.
| Event | Unchanged | Modified | Cancelled | New | Unmet after | km |
|---|---|---|---|---|---|---|
| 4 volunteers cancel | 310 | 82 | 0 | 0 | 0 | +277 |
| Shelter request halves | 386 | 0 | 6 | 4 | 0 | +50 |
| Shelter request grows | 392 | 0 | 0 | 4 | 0 | +97 |
| Unexpected donation to a shelter | 390 | 0 | 2 | 1 | 0 | +25 |
| +500 blankets at a centre | 392 | 0 | 0 | 0 | 0 | 0 |
| Centre loses half its blankets | 370 | 0 | 22 | 21 | 0 | +21 |
| Busiest road closes | 284 | 108 | 0 | 0 | 0 | +98 |
| Shelter beds full | 392 | 0 | 0 | 0 | 0 | 0 |
| Demand +25% | 392 | 0 | 0 | 167 | 0 | +2,331 |
| +500 blankets during the cold wave | 511 | 0 | 0 | 32 | 27,781 | +306 |

* Completed and in-transit deliveries are never changed. Conflicts with goods on the road are listed for a coordinator (one case in the road closure).
* 500 extra blankets change nothing in a normal winter, because need is already covered. In the cold wave they add 500 items. A control replan without the donation separates this from ordinary replanning gains (1 item).
* Original snapshots are never modified. Each replan is a new version with its parent's ID.

## 9. Runtime and reproducibility
Planning takes 6–54 s per method (median 9–22 s by scenario) on a laptop CPU; replanning takes under 5 s. Searches stop at node or solution limits, so repeated runs give the same plan. In two full evaluations 31 of 32 results were identical. The exception, nearest centre in the cold wave, reached the 40 s wall-clock limit and changed by 4% in distance. A slower machine may reach that limit more often.

## 10. Limitations
* **Data:** synthetic operations, hypothetical community points, assumed speeds, no traffic or turn restrictions. The "before" view ignores transport, so before/after is not a like-for-like comparison.
* **Model:** allocation and routing are separate steps. `balanced` and `equity_first` stop at the node limit in some shortages and are labelled `feasible_limit_reached`. Request order for first-come-first-served is a fixed random order.
* **Operations:** no perishability, loading-dock limits or staff shifts at centres.
* **Replanning:** single process only, with no stock locking or concurrency control.

## 11. Part 5 integration
`OptimizationEngine` needs no credentials or network. Inputs are validated Pydantic models, plans serialise with `plan.to_dict()`, and maps come from `export_geojson`. Part 5 still has to add persistent plans (they live in memory now), an approval workflow, transactional stock reservation, background jobs for planning, authentication and audit logs.

## 12. Verification
135 tests pass: 84 from Parts 1–3 and 51 for Part 4. They include hand-calculated optima, shortest paths against NetworkX, deliberate violations that the checker must catch, and replanning rules.
