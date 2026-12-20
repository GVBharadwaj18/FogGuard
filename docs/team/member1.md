# Member 1 (team leader): backend on AWS and dataset validation

**Goal:** the deployed Fog Mode app. Built with AWS SAM, it replays the recorded test period (19 Jan – 7 Feb 2026), evaluates every active journey each tick, and emails alerts through SNS exactly once. It runs on Amazon EventBridge (Scheduler, bus and rule), AWS Lambda, Amazon DynamoDB, Amazon SNS, Amazon S3 and Amazon SQS.

**You own:** `pipeline/` and `reports/data_card.md` (the data checks), `docs/DATA_VALIDATION.md`, `template.yaml`, `functions/*`, `fogmode/store.py`, `scripts/load_tables.py`, `scripts/build_replay.py`, `scripts/fogmode_cli.py`, `tests/test_handlers.py`.
**Read first:** design.md §7.3–7.5 (architecture, table items, Lambda functions), contracts C2 and C3 in [README.md](README.md).

## Before you start

- Install the AWS SAM CLI and the AWS CLI, and configure an account and region. Use your own sandbox account, and check that an SNS email subscription works in that region.
- Lambdas run **Python 3.13** and need only the standard library and boto3. Put `fogmode/` in a layer, or copy it into each function's `CodeUri` at build time.
- Until Member 3 delivers, call stub versions of the contract C2 functions (e.g. `p_miss` returns 0.5) so the whole pipeline runs end to end early.

## Tasks, in order

| # | Task | Done when |
|---|---|---|
| 0 | **Dataset validation** (Phase 1): `pipeline/check_raw.py` re-checks the raw data (16 checks), `pipeline/prepare.py`, `fetch_weather.py` and `build_rows.py` build `data/processed/`; leakage is tested (`tests/test_leakage.py`). Built together with Member 2. Findings in [DATA_VALIDATION.md](../DATA_VALIDATION.md) | **Done**: `reports/data_card.md`, 16 checks pass |
| 1 | **`template.yaml`**: DynamoDB table `fogmode` (pk/sk, on-demand, stream NEW_IMAGE, TTL `expires_at`, gsi1); S3 bucket for replay files; event bus `fogmode-bus` + rule `fogmode-evaluate`; EventBridge Scheduler at rate 1 min → IngestFn (disabled by default, so the demo controls time); the 4 functions; SNS topic `fogmode-alerts`; SQS `fogmode-dlq`. Least-privilege IAM per function. (No reserved concurrency: the account's Lambda limit is 10, and AWS refuses reservations then; conditional writes keep ticks safe) | `sam validate --lint` and `sam deploy` succeed |
| 2 | **`fogmode/store.py`**: `to_item` / `from_item` for every item in design.md §7.4 ↔ the plain dicts of contract C2. Numbers as `Decimal`, map keys as strings | Round-trip test for each item type |
| 3 | **`scripts/load_tables.py`**: TRAIN#/SCHED (with prior q10/q50/q90 from Member 2's B1), STATION#/META, WEATHER items for the test period, RUN items for the **10 days before** the replay start (for `last3_*`), CLOCK = 2026-01-19 00:00 IST | Item counts printed and matching `stops.parquet` |
| 4 | **`scripts/build_replay.py`**: test-period events for **every stop** of the scope trains (not only window stops; `delay_trend` needs the stop before the window), plus other trains' window-station reports from `reports.parquet` **if** Member 2 keeps the network or regime groups. Write `replay/<date>.jsonl` sorted by `event_ts` | Files in S3; an event count per day in the log |
| 5 | **IngestFn**: `{"advance_min": 5}` and `{"set_clock": "<ISO>"}` exactly as §7.5. Clock update conditional on version; RUN updates conditional on the report being newer. If the network groups ship, maintain `STATION#<code>/RECENT` (last 2 h) and `CORRIDOR/RECENT24`. Then PutEvents `TickIngested {as_of_ts}` | Sending the same tick twice changes nothing |
| 6 | **EvaluateFn**: load SCHED items once per container; query gsi1 for ACTIVE journeys; for each: build CONTEXT → `build_features` → model → `delay_dist_at_cnb` → `p_miss` → plan B → `apply_policy` → TransactWrite of the JOURNEY item (condition: `version` matches and `last_eval_ts < as_of`) plus a NOTIFY item when emailing. Keep `p_miss_history` (last 72 ticks) for the frontend | A late or duplicate tick changes nothing; one decision = one NOTIFY item |
| 7 | **NotifyFn** (DynamoDB stream, filter: INSERT with `sk` beginning `NOTIFY#`): claim PENDING → SENDING (or SENDING older than 60 s), publish to SNS with attribute `email_hash`, mark SENT. 2 retries, then `fogmode-dlq` | One NOTIFY item gives exactly one email; removing `sns:Publish` sends the message to the DLQ |
| 8 | **JourneyApiFn** (Function URL, AWS_IAM): POST/GET/DELETE exactly as contract C3. All the §7.5 validation, plus: email format, wrong types → 400. The owner `user_id` is a hash of the signed principal plus the browser's `x-fogguard-owner` key (required for Cognito guests: Function URLs don't pass the Cognito identity on), never the body; GET/DELETE of another caller's journey → 404. Repeat POST returns the same id (`attribute_not_exists`). SNS email subscription with filter `{"email_hash": [...]}`, one per address (SNS refuses a second subscription of the same address with a different filter). **For the browser:** a Cognito identity pool whose guest role may only call JourneyApiFn through its URL (`lambda:InvokeFunctionUrl`, plus `lambda:InvokeFunction` with `lambda:InvokedViaFunctionUrl`, which AWS now requires), with CORS on the Function URL limited to the frontend's origin | `curl` via the CLI and the frontend both work; bad input → 400, never 500 |
| 9 | **`scripts/fogmode_cli.py`**: register, status, delete; signs with SigV4 using your AWS credentials | Works against the deployed stack |
| 10 | **Alarms**: DLQ depth > 0; IngestFn or EvaluateFn errors; EvaluateFn duration > 30 s. Logs go to one log group per function, kept 14 days | Alarms and log groups in the template |
| 11 | **Frontend hosting** (with Member 4): a private S3 bucket + CloudFront distribution with Origin Access Control, default root `index.html`, HTTPS only; output `FrontendUrl`. CORS allows `http://localhost:5173` and the distribution's own address (read in the template, no parameter). **Done 19 Dec** (NEXT_STEPS.md §6) | The built frontend loads from `FrontendUrl` and can call the API |

## Edge cases you must handle

- **Duplicate, late or out-of-order ticks:** conditional writes on CLOCK `version` and the journey's `last_eval_ts`.
- **A burst of NOTIFY items, or a NotifyFn crash mid-send:** the claim with a 60 s takeover prevents double emails; SNS failures go to the DLQ after 2 retries.
- **The same POST sent twice:** same `journey_id`, no second subscription.
- **An email that hasn't confirmed its SNS subscription:** the journey is still created; the API response says confirmation is pending.
- **A clock jump** (`set_clock`): apply 3 days of earlier events so running trains have their history.
- **DynamoDB item size (400 KB):** RUN items hold one train-day; `p_miss_history` is capped at 72 entries.
- **EvaluateFn time limit:** load SCHED once per container, and batch-read RUN items (BatchGetItem, 100 at a time).
- **Security:** IAM auth on the API, the browser role limited to one action on one function, no secrets in the code, the replay bucket private.

## You receive / hand over

- **From Member 2:** `model/*.json` (bundled with EvaluateFn) and the B1 priors for SCHED items.
- **From Member 3:** the contract C2 functions.
- **To Member 4:** the deployed API URL, the Cognito identity pool id and the region, and a working `fogmode_cli.py` for the demo.

As team leader you also run the deploys (`scripts/deploy.ps1`), review pull requests against the contracts in [README.md](README.md), and keep the AWS account safe (root MFA, budget alert).
