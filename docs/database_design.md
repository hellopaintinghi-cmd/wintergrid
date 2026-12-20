# Database design

One DynamoDB table, two overloaded global secondary indexes (`gsi1`, `gsi2`), on-demand billing. Reservations change stock, the reservation, the delivery, the idempotency record, the audit entry and the outbox event **in one transaction**; keeping them in one table keeps access rules and backups simple too.

## Records
| Record | pk | sk | gsi1 (pk / sk) | gsi2 (pk / sk) |
|---|---|---|---|---|
| Donation centre | `CENTRE#id` | `META` | `TYPE#CENTRE` / id | |
| Stock ledger | `CENTRE#id` | `INV#resource` | | |
| Shelter | `SHELTER#id` | `META` | `TYPE#SHELTER` / id | |
| Shelter request | `SHELTER#id` | `REQ#request` | | `REQ#ZONE#zone` / status#request |
| Volunteer | `VOLUNTEER#id` | `META` | `TYPE#VOLUNTEER` / id | |
| User | `USER#sub` | `PROFILE` | `USERS#role` / entity#sub | |
| Notification | `USER#sub` | `NOTIF#time~event~type` | | |
| Reservation | `RESERVATION#id` | `META` | `CENTRE#id#RES` / status#time | `RES#active` / expiry time |
| Plan or proposal | `PLAN#id` | `META` | `PLAN#BY#sub` / status#time | `PLAN#kind` / status#time |
| Reservation batch | `PLAN#id` | `BATCH#n` | | |
| Operation (a plan and all its revisions) | `ROOT#id` | `META` | | `ROOT#active` / id |
| Delivery | `ROOT#id` | `ASG#shipment` | `VOLUNTEER#id#ASSIGN` / status | `ASSIGN#status` / time |
| Job | `JOB#id` | `META` | `JOB#BY#sub` / time | `JOB#status` / time |
| Audit entry | `AUDIT#entity#id` | time#id | `AUDIT#DAY#date` / time | |
| Outbox event | `OUTBOX#id` | `META` | | `OUTBOX#pending` or `#dead` / time |
| Processed event | `DONE#event` | `META` | | |
| Idempotency key | `IDEMP#sub#operation#key` | `META` | | |

Organisations are an `org_id` attribute. Forecast snapshots, planning snapshots, routes, comparisons and GeoJSON are gzipped JSON documents in S3 (a local folder in development) under `plans/<plan id>/`; DynamoDB stores the key.

## Access patterns
| Question | Query | Consistent read |
|---|---|---|
| Stock by centre and resource | pk `CENTRE#id`, sk `INV#` | yes |
| Stock of all centres at one instant | `TransactGetItems` on the ledgers | yes |
| Open requests by shelter / by zone | pk `SHELTER#id`, sk `REQ#` / gsi2 | yes / no |
| Deliveries by volunteer / by status | gsi1 / gsi2 | no |
| Deliveries of an operation | pk `ROOT#id`, sk `ASG#` | yes |
| Reservations by centre / due to expire | gsi1 / gsi2 `<= now` | no |
| Plans by coordinator and status / by status | gsi1 / gsi2 | no |
| Job status / queued and running jobs | pk / gsi2 | yes / no |
| Notifications by user, newest first | pk `USER#sub`, sk `NOTIF#` | yes |
| Audit by entity / by day | pk / gsi1 | yes / no |

There is no table scan; the Lambda roles do not even have `dynamodb:Scan`. Lists that can grow are paginated with an opaque cursor. Indexes lag slightly, so they only find candidates: **every decision that changes data re-checks a condition on the record itself.**

## Stock accounting
```
received_total = available + reserved + in_transit + delivered + unavailable + written_off
```
Each change is balanced and conditional, so this always holds and no bucket can go below zero.

| Action | Effect |
|---|---|
| Donation received | + available, + received_total |
| Donation announced / arrives | + incoming / incoming → available, + received_total |
| Reserve / release, cancel or expire | available → reserved / reserved → available |
| Pickup / delivery | reserved → in_transit / in_transit → delivered |
| Damage / restore / write off | available → unavailable / back / unavailable → written_off |
| Delivery returned / lost | in_transit → available / written_off |
| Loss of goods already promised | `pending_loss`, written off from the next units that become free; triggers replanning |

## Retention
TTL removes idempotency keys (48 h), outbox and processed-event records (14 days) and notifications (90 days). Reservations have **no** TTL: deleting one would leave its stock locked. Audit entries are kept.

## Limits
* Partitions like `ASSIGN#available` and `TYPE#SHELTER` hold one city comfortably. Several large cities need a city prefix in these keys.
* One ledger item per centre and resource serialises writes to it. That is what makes overbooking impossible; DynamoDB allows about 1,000 write units per second per partition and a transactional write costs two.
