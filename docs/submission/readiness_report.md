# Readiness report

20 December 2026. "Completed" means it was run and checked.

| Item | State | Evidence or reason |
|---|---|---|
| Website address | **Completed** | https://main.d2sm4vl9um2xtu.amplifyapp.com |
| API address | **Completed** | https://c4d556dwac.execute-api.ap-south-1.amazonaws.com/api/v1 |
| AWS services | **Completed** | Stack `wintergrid-dev` in Mumbai, 20 December 2026. 49 of 49 checks pass on AWS |
| Container image | **Completed** | Built with SAM for arm64 (1.9 GB, limit 10 GB). 24 of 24 checks pass inside it, read-only with 3,008 MB. Runs on Lambda |
| Production sign-in | **Partly completed** | Password sign-in through the website's library, roles and refusals pass on real Cognito. The sign-in form itself has not been used in a browser yet |
| Pages of the live site | **Partly completed** | Start and sign-in pages checked on desktop and phone size. Pages after sign-in not checked on the live site yet |
| Production concurrency | **Completed** | 70/50 claim and 1,000-blanket load test pass on real DynamoDB |
| Whole operation | **Completed** | From need to delivery on AWS, dead-letter queue empty |
| AI model | **Not used** | Bedrock is switched off and no model was called. The assistant runs with labelled fixed rules |
| Automated tests | **Completed** | 409 backend, 28 interface, 20 browser; lint, types and build clean |
| Failure handling | **Completed, local** | Duplicates, lost worker, expiry, weather, AI and map failures |
| Guided demo | **Partly completed** | Ten steps; stored results are labelled; safe reset. Plans are stored on AWS; the tour was run locally only |
| Submission files | **Completed** | Official rules still have to be compared |
| Video | **Completed** | [2 min 21 s, captions, no sound](wintergrid_demo.mp4). Recorded on a local copy; the end shows the live site |
| Slides | **Partly completed** | Outline ready |
| Git repository | **Partly completed** | Content checked; not created or published. Licence open |

## Found and fixed in this part
- The function that publishes events failed on empty fields as DynamoDB Local sends them. It is unknown whether AWS does the same; it now handles both.
- The image would have installed whatever package versions were newest. They are now fixed to the tested ones.
- Interrupted seeding could not be repeated. It can now.
- A new Lambda could need more than 29 s to load the models, so the request failed and loading started again. Loading now continues in the background, the website repeats the request, and a timer keeps four Lambdas loaded.
- Functions now use arm64, which is cheaper and needs no emulation to build on this Mac.

## Risks on AWS
- The account allows only 10 parallel Lambda runs. 20 parallel users caused 287 refused attempts, which were repeated; the slowest request took 16 s.
- Right after a deployment or with many visitors, forecasts can need 10 to 45 s once.
- Plans took 185 to 332 s on Lambda. The limit is 900 s.

## Limits
Synthetic demand and stock, demonstration zones instead of wards, no live traffic, no external security review, no verified humanitarian effect.

## Cost and removal
No fixed hourly prices. One large plan costs at most about $0.035 by list price; `python scripts/deploy_aws.py costs` shows the rest. `python scripts/deploy_aws.py remove --authorize ACCOUNT_ID` deletes everything.

## Your steps
1. After a restart of the Mac, start Docker with `colima start`. The tools are installed.
2. Sign in to the live site once with each demonstration account.
3. Send judges their access privately, and lock the accounts afterwards.
4. Compare the [submission checklist](submission_checklist.md) with the official rules.
5. Choose a licence, publish the repository, make the slides and submit.
