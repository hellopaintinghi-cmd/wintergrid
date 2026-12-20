# Pitch

## One sentence
WinterGrid helps relief organisations predict winter need, share limited supplies fairly and never promise the same blanket twice.

## 60 seconds
On a cold night, whether someone gets a blanket can depend on who called first.

WinterGrid changes that. It forecasts need for the next three days, zone by zone. It shows where blankets, food and shelter beds will run short. Then it proposes a delivery plan that protects the worst-served zone, not only the average.

In our simulated cold wave, first come, first served met 66% of need and left a zone with nothing. Our plan met the same total and reached every zone.

A coordinator approves each plan. Stock is reserved in a single database transaction, so two teams can never claim the same blankets. If a shelter's need changes, a new proposal appears.

It is designed for AWS: DynamoDB keeps the stock correct, Lambda runs the models, and queues make sure no event is lost. Our demand data is synthetic. Our next step is a pilot with a relief organisation.

WinterGrid. Because warmth shouldn't be a matter of luck.

## Three minutes
Use the [demo script](demo_script.md).
