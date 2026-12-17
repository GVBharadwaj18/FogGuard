# Next steps

Ordered by dependency. Phase numbers and section numbers (§) refer to [FINAL_PLAN.md](FINAL_PLAN.md); owners follow the module split in [architecture.md](architecture.md). What already exists is in [PROGRESS.md](PROGRESS.md).

## 0. Team decisions (block Phases 2 and 4)

| Decision | Options | Recommendation |
|---|---|---|
| Live feed for Indian Railways | NTES has no public API. Options: a third-party live-status API (paid, check terms), or no live mode | Make the demo **replay-only** (`LiveFeedEnabled=false`). Keep LIVE behind the adapter for later |
| Alert channel | Email, SMS | **Email first.** SMS to Indian numbers needs DLT sender registration and the SNS SMS sandbox lifted, which takes days to weeks (§5) |
| Frontend → API auth | The Function URL uses AWS_IAM, which a browser can't sign without credentials | Cognito identity pool, or keep the CLI for the demo and have the frontend read from a replay JSON |

## Phase 0: Deploy the empty stack (Member 3, ~1 h)

- [ ] Install AWS SAM CLI. Run `sam validate --lint`, then `sam build --use-container` (Windows) and `sam deploy --guided`.
- [ ] Confirm the table has TTL ENABLED and a stream. Confirm EventBridge can write to `fogmode-dlq` and `/aws/events/fogmode-audit`: send one test event, then check the queue and the log group.
- [ ] `aws sns publish` reaches a confirmed email address.
- [ ] Python: Lambda runs 3.13, the local machine has 3.10. Either install 3.13 or keep the code 3.10-compatible (it is today).

## Phase 1: Timetable and journey registration (Member 3, ~3 h)

- [ ] `scripts/load_timetable.py`: build `TRAIN#/SCHED`, empty `TRAIN#/STATE`, `ROUTE#from#to` items and `STATION#/META` from `data/processed/actuals.parquet` + `config/corridor.json`. Indian data has no GTFS zip; these two files replace it.
- [ ] `fogmode/store.py`: to/from DynamoDB item converters for `Journey`, `TrainState` and `TrainSchedule`. Use `Decimal` for numbers and string keys for the stop maps.
- [ ] JourneyApiFn: ROUTE lookup within ±60 s of `sched_dep_local` (IST), slack 0–3 h, `attribute_not_exists(pk)` put, SNS subscribe with a `user_id` filter policy, GET and DELETE.
- [ ] `scripts/fogmode_cli.py` with SigV4 signing.

## Phase 2: Ingestion (Member 4 + Member 3, ~2 h for REPLAY)

- [ ] IngestFn REPLAY: batch-read STATE, run `apply_observation`, conditional write on `observed_ts`, keep FEED health in DynamoDB (it's in memory today), `PutEvents TelemetryIngested`.
- [ ] Validate every emitted event against `schemas/telemetry_ingested.schema.json` in a unit test (`jsonschema` is already in the dev requirements).
- [ ] LIVE only if decision 0 picks a feed: write an adapter that emits `TrainObservation`, archive the raw feed to S3, read the API key from SSM (the template has no SSM read permission yet).

## Phase 3: Evaluate (Member 4, ~4 h)

- [ ] EvaluateFn: gsi1 query → batch reads → ROUTE candidate query using the new window (−4 h / +6 h) → `assess_risk` → `apply_policy` → `advance_journey` → conditional update, or TransactWrite with the `NOTIFY#` item.
- [ ] **Speed (plan change C12):** seed candidate draws by `(train_key, stop, kind)` instead of per journey, and reuse them across journeys within one check. Without this, 1,000 journeys with 12 candidates take about 63 s locally, more than the 60 s timeout.
- [ ] Policy tests the plan lists that don't exist yet: one-check glitch → no alert; AT_RISK→RECOVERED→AT_RISK blocked by cooldown; plan B stays the same; LEG1_CANCELLED and CONNECTED end the journey.
- [ ] Load the model safely: if `delay_quantiles.json` fails to load, fall back to BASELINE and emit a metric. Today an exception would crash EvaluateFn.

## Phase 4: Delivery (Member 3, ~2.5 h)

- [ ] NotifyFn: claim (PENDING, or SENDING older than 60 s) → supersede check → publish → SENT.
- [ ] Per-kind SMS templates of 160 characters or fewer that keep plan B and the stale-data note. `format_sms_body` currently truncates, which can cut plan B off.
- [ ] Bedrock (optional, email only). The default model id in `bedrock_explainer.py` is an old Claude 3 Haiku id; check which models your Bedrock region still offers before you enable it.
- [ ] Alarms: DLQ depth > 0, IngestFn errors, no EvaluateFn run for 3 min, EvaluateFn duration > 30 s.

## Phase 5: Snapshots, baseline, backtest (Member 2, ~5 h)

- [ ] `dataset/build_snapshots.py`: full version. One row per (train, target, ARR/DEP, minute) from `feed_steps*.jsonl`. Label `label_resid_sec`, then run the three leakage checks (§2.5). Write `data/processed/snapshots.parquet`.
- [ ] Extend `train/fit_baseline.py`: separate change tables for fog and clear weather (fog median growth is +37 min vs +6 min clear), and fit `k_age` from snapshots.
- [ ] `eval/backtest.py`: run `assess_risk` once per journey-minute, then `apply_policy` + `advance_journey` over the threshold grid. Report the §2.6 metrics and calibration on val, and write the chosen thresholds to `params.json`.
- [ ] Hand-check the backtest targets against this corridor's base miss rate (see PROGRESS.md). Some targets may need restating.

## Phase 6: ML model (Member 2, ~3.5 h)

- [ ] `train/train_delay_model.py`: LightGBM quantile models on FEATURES_V1, export with feature ranges, parity test against `booster.predict` (≤ 1e-6).
- [ ] FEATURES_V2 experiment: add `fog_severity_at_target` (Open-Meteo, from `fogmode/weather.py`). Ship it only if it beats V1 on validation; it also needs IngestFn to fetch weather hourly.
- [ ] Ship-or-not report (§2.6), then one run on test.

## Phase 7: Demo (Member 1 + all, ~3 h)

- [ ] Choose real S1–S4 cases from the Dec 19–22 2025 fog wave in `journeys.parquet`. Save the expected notification sequences and wire `sim/replay.py --assert` to the deployed demo stack.
- [ ] Frontend: journey status, `p_miss` gauge, plan B, timeline, and station fog from Open-Meteo.
- [ ] Failure drills: a glitch, a feed outage, duplicate events, an SNS failure going to the DLQ.
