# Deploying to AWS

**Not executed yet.** These steps create billable resources in your account. Nothing here needs AWS keys in a file or a chat: the scripts use the sign-in of the AWS CLI.

## 1. Prepare (once)
Tools. Docker must be running, because the functions are a container image. Docker Desktop works instead of Colima.
```bash
brew install awscli aws-sam-cli colima docker docker-buildx
```
```bash
colima start --cpu 4 --memory 8 --disk 60
```
With Colima, SAM also needs its address in this terminal:
```bash
export DOCKER_HOST="unix://$HOME/.colima/default/docker.sock"
```
Sign in yourself. Prefer temporary credentials (IAM Identity Center) over long-lived keys, and do not use the root user.
This opens the browser and stores only temporary credentials:
```bash
aws login --profile wintergrid --region ap-south-1
```
Organisations with IAM Identity Center can use `aws configure sso` instead. Then set the profile in this terminal:
```bash
export AWS_PROFILE=wintergrid
```
Check account, region, tools and the limit for parallel functions. This only reads:
```bash
python scripts/deploy_aws.py check
```
New accounts have lower Lambda limits ([AWS quotas](https://docs.aws.amazon.com/lambda/latest/dg/gettingstarted-limits.html)). Ask for an increase of "Concurrent executions" if `check` shows less than 50.

## 2. Know the cost
```bash
python scripts/deploy_aws.py costs
```

## 3. Deploy
Replace `ACCOUNT_ID` with the number from `check`. It is your explicit permission for each step. The default region is Mumbai (`ap-south-1`).

| Step | Creates |
|---|---|
| `site` | An empty Amplify app, so that the website address is known |
| `backend` | The stack of `aws/template.yaml`. Shows the changes and asks before it applies them |
| `data` | 278 synthetic records and no users; safe to repeat |
| `users` | Four demonstration accounts, one per role |
| `publish` | Builds and uploads the website, then opens it |
| `demo` | The two stored plans of the guided demo |

```bash
python scripts/deploy_aws.py site --authorize ACCOUNT_ID
```
```bash
python scripts/deploy_aws.py backend --authorize ACCOUNT_ID --email you@example.org
```
Confirm the e-mail from AWS to receive alarms. `--email` also creates budget warnings at 50, 80 and 100% of $10 a month (`--budget` changes it). A budget warns; it does **not** stop charges.
```bash
python scripts/deploy_aws.py data --authorize ACCOUNT_ID
```
```bash
python scripts/deploy_aws.py users --authorize ACCOUNT_ID
```
```bash
python scripts/deploy_aws.py publish --authorize ACCOUNT_ID
```

## 4. Verify on AWS
```bash
python scripts/verify_deployment.py --authorize ACCOUNT_ID --workflow
```
It tests sign-in, roles, refused tokens, CORS, the 70/50 claim, a load test, expiry, response times, cold starts and the whole operation. Temporary accounts are removed at the end. Results go to `data/processed/backend/verification_aws.json`. The workflow changes the demonstration data, so reset and prepare the demo afterwards:
```bash
python scripts/deploy_aws.py reset --authorize ACCOUNT_ID
```
```bash
python scripts/deploy_aws.py demo --authorize ACCOUNT_ID
```
Then check the website in a browser, on a computer and a phone: all pages, reload on `/app/plans`, a plan map (comes from S3), and no blocked requests in the console.

## 5. Access for judges
- `users` writes random passwords to `.local/demo-access-dev.json`. The file is readable only by you and ignored by Git.
- Send them privately through the field the organiser provides. Never put them in the README, a video or a public page.
- The accounts see only synthetic data and have no AWS permissions. The coordinator account can change the demonstration data, so use `reset` when needed.
- After judging, or if a password leaks:
```bash
python scripts/deploy_aws.py lock --authorize ACCOUNT_ID
```

## 6. Assistant with Amazon Bedrock (optional)
Without this, the assistant answers by fixed rules at no extra cost.
1. In the Bedrock console, check that Amazon Nova 2 Lite is still offered and that the account may use it. The template's default profile is global, so requests may be processed outside India.
2. Repeat `backend` with `--ai` (and the same `--email`). This is billed per token. Only the API function gets `bedrock:InvokeModel`, and only for that profile and Nova models.
3. Ask for a briefing, a zone explanation, a shortage, a cold wave, a comparison and a plan draft. Each answer must say that a model wrote it.

Gemini is not offered in the template, because its key would need a secret store.

## 7. Remove everything
Deletes the stack, users, data, stored plans and website after a typed confirmation:
```bash
python scripts/deploy_aws.py remove --authorize ACCOUNT_ID
```
Then check the Billing console. `sam` may leave its shared bucket `aws-sam-cli-managed-default`.

## Notes
- Real operations: add `RetainData=true` (deletion protection and backups) by hand. The reset step then refuses to work.
- Git-based hosting is possible with [amplify.yml](../amplify.yml) and [customHttp.yml](../customHttp.yml): connect the repository, choose the monorepo root `frontend`, set `VITE_API_URL`, `VITE_AUTH_MODE=cognito`, `VITE_COGNITO_USER_POOL_ID` and `VITE_COGNITO_CLIENT_ID` from the stack outputs, and add this rewrite:
```json
[{"source": "</^[^.]+$|\\.(?!(css|gif|ico|jpg|js|json|mjs|png|svg|txt|webp|woff|woff2)$)([^.]+$)/>", "target": "/index.html", "status": "200"}]
```
- AWS now recommends its newer Amplify for new apps. The scripts use Amplify Hosting, which is still documented and fits a static site without Git.
