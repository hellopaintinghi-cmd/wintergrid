# Deployment checklist

Commands are in [aws/deployment.md](../../aws/deployment.md). Tick a box only after seeing the result on AWS.

## Verified without AWS
- [x] Template passes cfn-lint, also with the budget warning
- [x] Image content is complete: engines run from exactly the copied files, read-only
- [x] Every package is pinned and has a Linux arm64 wheel
- [x] Five Lambda entry points work in production mode on emulators (24 checks)
- [x] AWS CLI, SAM CLI and Docker installed
- [x] Container image built; the 24 checks also pass inside it
- [x] Seeding can be repeated; reset refuses data that is not synthetic
- [x] Passwordless development sign-in cannot start in production
- [x] Verification script rehearsed locally (43 checks)

## Needs you
- [x] Signed in with your own profile, not as root
- [x] Costs read and deployment authorised with your account number

## On AWS
- [x] `site`, `backend`, `data`, `users`, `publish`, `demo` completed
- [x] Container image accepted by Lambda
- [ ] Alarm e-mail confirmed (no address was set)
- [x] `verify_deployment.py` passed; result file kept
- [x] 70/50 claim and load test passed on real DynamoDB
- [x] Whole operation passed, dead-letter queue empty
- [x] Response times and cold starts recorded
- [x] Start and sign-in pages checked in a browser, desktop and phone size
- [ ] Pages after sign-in checked on the live site
- [ ] Optional: real Bedrock answers checked and recorded
- [x] Documents updated with the measured AWS results
- [ ] Judges' access sent privately
- [ ] Reminder set to lock the accounts and remove the stack
