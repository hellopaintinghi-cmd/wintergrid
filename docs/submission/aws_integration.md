# AWS integration

**Status: live** at https://main.d2sm4vl9um2xtu.amplifyapp.com since 20 December 2026, with synthetic data. 49 of 49 checks pass on AWS, from sign-in to a confirmed delivery. Bedrock and e-mail warnings are switched off.

| Service | Why this one |
|---|---|
| **DynamoDB** | Conditional transactions are the core of stock safety. Billed by request, so an idle relief system costs little |
| **Lambda** (arm64 container) | Cold waves bring short peaks. One image holds API, models and solver; they exceed the 250 MB zip limit |
| **EventBridge and SQS** | A plan takes minutes, longer than an API request may. Queues retry, and failed work goes to a dead-letter queue |
| **DynamoDB Streams** | Events are written in the same transaction as the data, so none is lost if a function stops |
| **Cognito and API Gateway** | Invited accounts with four roles. Tokens are checked at the gateway and again in the API |
| **S3** | Large maps go directly to the browser by links that expire after five minutes |
| **Amplify Hosting** | HTTPS, global delivery and security headers for the website |
| **CloudWatch, SNS, Budgets** | Alarms for failed work, cost warnings by e-mail |
| **Bedrock** (optional) | Model access by role, without a key to store |

## Security
- Each function has only the actions it needs. No function may scan or delete the table.
- The document bucket blocks public access and requires TLS.
- The local sign-in without password refuses to start in production or on Lambda. This is tested.
- Keys are never in the website. Bedrock uses the role of the function.

## Cost
Nothing has a fixed hourly price. From the public price list for Mumbai (19 December 2026), one 72-hour plan costs at most about $0.035. This is calculated, not billed. `python scripts/deploy_aws.py costs` shows the details.
