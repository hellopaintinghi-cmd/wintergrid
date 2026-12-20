# Questions judges may ask

**Is the data real?** Weather (Open-Meteo, ERA5) and roads (OpenStreetMap) are real. Population is estimated. Stock, shelters, volunteers and demand are synthetic, and the interface says so.

**Then what does forecast accuracy mean?** That the models recover simulated demand better than repeating the last value, by 27 to 30%. Real accuracy needs real data.

**Why not simply share proportionally?** It is a good method. In our severe simulation it is as fair as ours. WinterGrid drives 3.7% less and adds vehicle limits, opening hours, routes, stock safety and replanning.

**Is the plan optimal?** Small plans can be proven optimal in their amounts. Large plans stop at a time limit and are valid, not proven optimal. Routes are heuristic.

**What if two teams click at the same time?** One transaction succeeds. The other sees too little stock and is refused. We tested 1,875 requests on DynamoDB Local.

**Did you test that on AWS?** Not yet. The test script for AWS is ready, and we will show its results separately from the local ones.

**What does the AI do?** Machine learning forecasts demand. The assistant explains results with checked tools. It cannot approve, reserve or change data. So far it has only run with fixed rules, not with a live language model.

**Can the system deny someone help?** No. It scores zones, not people, and a coordinator decides about every plan.

**Why serverless?** Cold waves bring short peaks and long quiet periods. Nothing in the stack has a fixed hourly price.

**What does it cost?** From list prices, one large plan costs at most about $0.035. We have no real bill yet.

**What about privacy?** The demonstration has no real people. A pilot needs consent, retention rules and a legal review before personal data is added.

**What happens without internet?** The server needs it. A lost connection is shown clearly and nothing is falsely confirmed. Full offline use for volunteers is future work.

**What was hardest?** Keeping stock, deliveries and plans consistent while several people and background jobs change them.

**What comes next?** Interviews and a small pilot with one relief organisation, then real data.
