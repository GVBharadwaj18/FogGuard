# FogGuard

Train delay prediction and connection-risk alerts for Indian Railways, built for the North Indian fog season.

1. **Delay predictor (ML).** Given a train's latest reported delay at one station, it predicts the arrival delay at a later station, with a likely range (10th–90th percentile). It learns from one year of real recorded data (Feb 2025 – Feb 2026).
2. **Fog Mode app (AWS).** A passenger registers a two-train journey that changes at **Kanpur Central (CNB)**. The app emails an alert when the connection is at risk, plus the next train that can still be caught. It runs on Amazon EventBridge, AWS Lambda, Amazon DynamoDB and Amazon SNS, replaying real recorded data from 19 Jan – 7 Feb 2026, a period the model never trains on.

**The full implementation plan is [design.md](design.md).** Every decision, dataset, input, threshold and phase is there, along with the data checks already run. The team split is in [docs/team/](docs/team/README.md); [docs/DATA_VALIDATION.md](docs/DATA_VALIDATION.md) is a teammate's earlier data check (commit `59ebfb3` has their parallel pipeline).

> This repo replaced an earlier version on 18 Dec 2026 (different datasets, 16 stations, GTFS-style design). That version is still in the git history at commit `0f67bc5`.

## Status

| Phase | What | Status |
|---|---|---|
| 1 | Setup, download, data checks | Done: `reports/data_card.md` (16 checks pass) |
| 2 | Data preparation | Done: `data/processed/stops.parquet` (25 columns, weather joined) |
| 3 | Exploratory analysis | Done: `reports/eda.md` |
| 4 | Training rows and features | Done: `rows_{train,val,test}.parquet`, 24 inputs |
| 5 | Models and evaluation | Done: LightGBM-V2 ships (val MAE 36.8 vs baseline 41.9), `reports/model_report.md` |
| 5b | Model comparison | Done: LightGBM, XGBoost, CatBoost, Random Forest; `reports/model_comparison.md` |
| 6 | Risk, alert policy, backtest | Done: θ_alert 0.6; test: 86% of misses alerted ≥ 30 min ahead, 8% false alarms, `reports/backtest_report.md` |
| 7 | AWS app | Done: deployed (stack `fogguard`, ap-south-1), 54 tests pass |
| 8 | Demo, tests, documentation | Demo driver done (S1/S2/S3 pass on the stack); frontend and final README next: **[NEXT_STEPS.md](NEXT_STEPS.md)** |

Phase 7 is deployed (ap-south-1) and Phase 8's demo runs: `eval/pick_demo.py` picks S1/S2/S3 from the test period and `scripts/replay_fast.py --assert` passes all three twice in a row on the deployed stack. The frontend is built and hosted at https://d2ip5vbycp9nkk.cloudfront.net; [NEXT_STEPS.md](NEXT_STEPS.md) lists what is left.

## Data (not in this repo)

The data is about 1 GB, and the delay dataset has no stated licence, so `data/` is git-ignored. Each person downloads it into `data/raw/`:

| File | Source |
|---|---|
| `combined_delay.csv`, `combined_schedule.csv`, `train_details.csv`, `station_full_names.csv` | Kaggle, [Indian Railways - Delay Dataset](https://www.kaggle.com/datasets/rxydenxd/indian-railways-delay-dataset) (Download button, unzip) |
| `stations.json` | [datameet/railways stations.json](https://raw.githubusercontent.com/datameet/railways/master/stations.json) |
| Weather (incl. visibility) | Fetched by `pipeline/fetch_weather.py` from the [Open-Meteo Historical Forecast API](https://open-meteo.com/en/docs/historical-forecast-api). Nothing to download |

These sources are read once, offline, to build the dataset; the running app uses only AWS services (below). Keep your copy of `data/` in the project's private S3 bucket, not in git.

These are in the repo, under `config/`:
- `holidays.csv`: the 2025 and 2026 government gazetted holidays (DoPT Annexure-I).
- `station_renames.csv`: stations renamed since 2016, mapped to their old codes.
- `params.json`: every number the system uses.

## Setup

```bash
python --version            # 3.13
pip install -r requirements.txt
python pipeline/check_raw.py   # Phase 1: re-checks data/raw and writes reports/data_card.md
pytest                       # handler tests run on a mocked AWS (moto)
```

## Deploy (Phase 7)

Needs the AWS CLI logged in (`aws login` or `aws configure`) and the SAM CLI (`pip install aws-sam-cli`).

```bash
python scripts/build_lambda.py           # build/lambda: code + exported model + params (no data/)
sam validate --lint
sam build
sam deploy --guided                      # stack name: fogguard; answer Y to "JourneyApiFn Function Url has no authentication" (it uses AWS_IAM)
python scripts/load_tables.py            # TRAIN, RUN, WEATHER, CLOCK items (about 3,000)
python scripts/build_replay.py           # test-period reports to S3, one file per day
python scripts/fogmode_cli.py register --email you@example.com --date 2026-01-25 --leg1 <train> --leg2 <train> --dest <code>
#   confirm the SNS subscription email, then drive the replay:
python scripts/fogmode_cli.py tick --set-clock 2026-01-25T06:00:00+05:30
python scripts/fogmode_cli.py tick       # +5 replay minutes; or deploy.ps1 -Demo for the self-running demo loop
python eval/pick_demo.py                 # demo scenarios S1/S2/S3 -> build/demo_scenarios.json
python scripts/replay_fast.py --email you@example.com --assert   # replays all three on the stack (2–6 min each)
```

Deployed so far: stack `fogguard` in ap-south-1. Notes:
- **Demo loop (for judging):** `powershell -File scripts/deploy.ps1 -Demo` turns on the 1-minute scheduler, which replays
  the foggy morning of 22 Jan (07:45–10:45, scenario S3) over and over, and the site shows a "Try the fog demo" button.
  A deploy without `-Demo` turns it off. While it runs, `replay_fast.py` refuses to start (both would move the clock).
- **One command:** `powershell -File scripts/deploy.ps1` (build_lambda, validate, sam build, sam deploy). Redeploy only
  when `functions/`, `fogmode/`, `model/`, `config/` or `template.yaml` change; an expired login never needs a redeploy.
- **`aws login` + Windows Application Control:** SAM and boto3 need the `awscrt` DLL to read an `aws login` session, and
  Windows may block it ("An Application Control policy has blocked this file"). Fix (once): add a profile to
  `~/.aws/config` that asks the AWS CLI for keys and renews them itself:
  `[profile fogguard-auto]` / `credential_process = "C:\Program Files\Amazon\AWSCLIV2\aws.exe" configure export-credentials --profile fogguard --format process` / `region = ap-south-1`,
  then `$env:AWS_PROFILE="fogguard-auto"` in each terminal. Re-run `aws login --profile fogguard` when that session ends.
  The older one-off way (keys last ~15 min): `$c = aws configure export-credentials --profile fogguard --format process | ConvertFrom-Json;
  $env:AWS_ACCESS_KEY_ID=$c.AccessKeyId; $env:AWS_SECRET_ACCESS_KEY=$c.SecretAccessKey; $env:AWS_SESSION_TOKEN=$c.SessionToken;
  $env:AWS_DEFAULT_REGION="ap-south-1"`, then run `sam deploy` / the scripts without `--profile`.
- **No reserved concurrency:** new accounts have a Lambda limit of 10, and AWS refuses any reservation then. Duplicate or
  overlapping ticks are still safe: CLOCK and journey writes are conditional (`version`, `last_eval_ts`).

## Frontend (`frontend/`)

**Live: https://d2ip5vbycp9nkk.cloudfront.net** (press "Try the fog demo" while the demo loop runs).

A static React page served from S3 + CloudFront: register a two-train journey through Kanpur Central, then watch its
risk, both trains' expected times, plan B and the alerts sent. Built and tested against the deployed API; the full plan
and the design choices are in [NEXT_STEPS.md](NEXT_STEPS.md).

```powershell
cd frontend
npm install
# frontend/.env.local (not committed): VITE_MOCK=1 for sample data, or 0 with the stack's ApiUrl and IdentityPoolId:
#   VITE_MOCK=0  VITE_API_URL=<ApiUrl>  VITE_IDENTITY_POOL_ID=<IdentityPoolId>  VITE_REGION=ap-south-1
npm run dev                                  # http://localhost:5173 (CORS allows it and the CloudFront site)
npm test                                     # dropdown rules = the API's journey checks
node scripts/api_check.mjs <confirmed email> # the deployed API, called exactly as the browser calls it
# publish: build against the real API, upload, clear the CDN cache (ids are stack outputs)
$env:VITE_MOCK="0"; npm run build
aws s3 sync dist s3://<FrontendBucketName> --delete
aws cloudfront create-invalidation --distribution-id <FrontendDistributionId> --paths "/*"
```

Hosting: waiting for AWS to verify the account for CloudFront (NEXT_STEPS.md §6).

## Layout

```
config/     params.json  holidays.csv  station_renames.csv
fogmode/    pure core: features, quantiles, risk, policy, model (tree walker), store
pipeline/   check_raw, prepare, fetch_weather, build_rows
train/      baselines, train_models, export
eval/       evaluate, backtest, pick_demo
functions/  Lambda handlers: journey_api, ingest, evaluate, notify
scripts/    build_lambda, load_tables, build_replay, fogmode_cli, stack, replay_fast
model/      exported model files (Phase 5)
reports/    data_card, eda, model_report, backtest_report
tests/
template.yaml   AWS SAM: table, bus, rule, scheduler, bucket, 4 functions, SNS topic, dead-letter queue
```

## AWS services used

Everything that runs is on AWS (one SAM stack, ap-south-1):

| Service | Use |
|---|---|
| AWS Lambda | IngestFn, EvaluateFn, NotifyFn, JourneyApiFn (Function URL, IAM auth) |
| Amazon DynamoDB | Trains, runs, weather, journeys, notifications (stream → NotifyFn) |
| Amazon S3 | Replay files; frontend files; data and model copies |
| Amazon CloudFront | Serves the frontend over HTTPS |
| Amazon Cognito (identity pool) | Guest credentials for the browser, allowed to call only the journey API |
| Amazon EventBridge | Bus and rule (tick → EvaluateFn), Scheduler (1-minute replay tick, off by default) |
| Amazon SNS | Alert emails |
| Amazon SQS | Dead-letter queue for failed notifications |
| Amazon CloudWatch | Logs (one group per function, kept 14 days) and 4 alarms |
| AWS CloudFormation / SAM | Deploys all of the above |

## Data credits

- Delay data: RXYDENXD on Kaggle, scraped from etrain.info.
- Weather: Open-Meteo (CC BY 4.0).
- Station coordinates: datameet/railways.
- Holidays: Department of Personnel and Training, Government of India.
