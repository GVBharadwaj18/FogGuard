# Fog Mode: final plan

You're taking two trains and the first is running late. Enter both legs and get a heads-up if your connection is at risk, with the next service you could take. **The hard part:** deciding when to alert when train updates are patchy and the time it takes to change platforms varies.

This is the team's original plan adapted to the corridor we actually built: **16 North India fog-belt stations on Indian Railways**, Nov 2025 – Feb 2026, with real delays. Changes from the original plan are tagged **[C1]…[C14]** where they apply and are listed together first. Everything untagged is the original plan unchanged. Status of each part: [PROGRESS.md](PROGRESS.md). What to do next: [NEXT_STEPS.md](NEXT_STEPS.md).

Stack: AWS SAM, Python 3.13 Lambdas, EventBridge, DynamoDB, SNS. Scope: one corridor and under 1,000 journeys running at once. "Next service" means a direct train from **the same interchange to the same destination**; re-planning leg 1 or switching interchange is out of scope.

## Changes from the original plan

| # | Original | Now | Why |
|---|---|---|---|
| C1 | GTFS static + GTFS-RT | Indian Railways timetable and actuals (`pjay-in/indian-railways-delays`) + RSTGCN network + Open-Meteo weather. **Replay is the primary mode.** LIVE stays behind the adapter until there's a feed | NTES has no public live API. The GTFS-RT adapter is kept for any GTFS corridor |
| C2 | Baseline = split normal around the last delay, σ0 45 s, k_run 8 | **Empirical table**: quantiles of how much delay changes vs remaining scheduled run time, fitted on the train split by `train/fit_baseline.py`. Split normal stays as the fallback for a corridor with no data | Real delays here: median 23 min, q95 251 min. Over 45 min of running, the change is q05 −8 / median +8 / q95 +49 min; over 2.6 h, q95 +109 min. The original σ ≈ 4 min is off by about 10×, and the original assumed no drift |
| C3 | Prior for a train with no reports [−30, 0, 30, 120, 420] s | Fitted: [0, 4, 22, 70, 259] min | Same reason |
| C4 | Hard fact "arrivals at most 2 min early" | Floor = 0.1% quantile of observed arrival delay, currently −30 min | 1.6% of arrivals here are more than 2 min early (minimum −72 min). A hard fact must not be violated by real data |
| C5 | Expire 3 h after leg 2's scheduled departure | Expire 3 h after the **later** of leg 2's scheduled departure and leg 1's estimated arrival | 8.5% of stops are more than 3 h late. The original rule would end journeys still in progress |
| C6 | Plan-B window: median(A) −30 min to +2 h | −4 h to +6 h | Trains are sparse (27% of journeys have no direct alternative within 4 h), and an earlier train running hours late is a real option |
| C7 | MISSED after `missed_streak ≥ 2`, sharing the `debounce` parameter | Own parameter `missed_confirm_evals = 2`, not part of the tuning grid | The grid tries debounce = 1, which would make the irreversible replan single-shot |
| C8 | Leg 2 "treated as departed" if `as_of > median(D) + 300 s` | Uses the **predicted** median (schedule + predicted delay), not the cut-off one | The "no earlier than now" cutoff keeps median(D) ≥ now − 60 s, so as written the rule could never fire |
| C9 | Policy outputs counters; persisting them is implicit | One pure function `advance_journey(journey, decision, assessment)` used by EvaluateFn, replay and backtest | Without saving the notified plan B, BACKUP_CHANGED re-fires after every cooldown |
| C10 | Simulator on a GTFS timetable | **Real actuals + synthetic patchiness**: true delays come from data, only the reporting is degraded (drops, dark periods, backlog, glitches, outages). One replay file per split | Better ground truth. The ML check (§2.6) needs validation and test days, not just training days |
| C11 | Journeys from timetable connections | Also exclude connections where leg 1 itself continues to the destination | 15% of generated journeys were ones nobody would change trains for |
| C12 | Monte Carlo seeded per (journey, train) | Seed candidate draws per (train, stop, kind) and reuse them across journeys within one check | Measured 63 ms per journey with 12 candidates, so 1,000 journeys ≈ 63 s, over the 60 s EvaluateFn timeout |
| C13 | Messages: templates | SMS always uses the template. Amazon Bedrock may phrase **email** only, with the template as fallback | SMS must stay ≤ 160 characters and always carry the stale-data note |
| C14 | No weather | Open-Meteo visibility is used to analyse fog and for the **FEATURES_V2** experiment, which ships only if it beats V1 on validation | Fog is the strongest signal in the data: median delay growth between stops is +37 min in fog vs +6 min clear. But at runtime it needs a weather fetch |

Note on the original §1.2 sanity table: it assumes leg 2 leaves **exactly** on schedule. The code reproduces it to within ±0.01 under that assumption (`tests/test_plan_checks.py`). If leg 2 is "on time" with ordinary uncertainty, each value is 0.03–0.08 lower.

## The five decisions everything else follows from

1. **Risk is a probability, not a minutes threshold.** `p_miss` is estimated by Monte Carlo from three things modelled separately: when leg 1 arrives, when leg 2 leaves, and how long the transfer takes.
2. **When to alert is a policy on top of `p_miss`.** The bar drops as the interchange gets closer, and drops further when missing the train is costly. An alert must hold for two checks in a row (debounce) unless the deadline is close. A gap between the alert and all-clear thresholds (hysteresis) and a cooldown stop flip-flopping. Irreversible actions (declaring MISSED and switching the user to plan B) need hard facts or repeated near-certainty.
3. **Silence widens uncertainty; it doesn't invent delay.** The estimate only moves later when the train normally reports, the feed is healthy, and the train should have arrived by now. Hard facts (cancelled, arrived, no early departures) override every model.
4. **ML is used only where data exists.** A quantile model learns how a train's delay changes when reports are patchy. Transfer time uses a statistical estimate; lifecycle and alerting are rules. The model ships only if it beats the baseline on held-out days.
5. **Pure logic core, thin Lambda handlers.** One pure Python package (`fogmode/`) is used unchanged by the Lambdas, the replay, the dataset builder and the backtest. Decision time is an input (`as_of_ts`), never the system clock. So the same code runs live, in a 20× replay demo, and in offline evaluation.

---

## 1. Decision logic under uncertainty

### 1.1 Definition

At evaluation time `t = as_of_ts`:

| Symbol | Meaning |
|---|---|
| A | leg-1 train's actual arrival at the interchange |
| D | leg-2 train's actual departure from the interchange |
| T | the user's transfer time (leg-1 doors open → aboard leg 2) |
| c | door-close margin, `door_close_margin_sec` = 30 s |

The connection is made exactly when **A + T + c ≤ D**, so **p_miss(t) = P(A + T + c > D | everything known at t)**.

"At risk" means `p_miss ≥ θ_alert(τ, W)`, confirmed as in §1.4. τ = median(A) − t is the time until reaching the interchange; W is how much later plan B leaves than leg 2.

### 1.2 Modelling A, D and T

**Delay distributions (A and D).** For any train and target stop, a predictor returns five delay quantiles (q05, q25, q50, q75, q95). There are two predictors with the same output:

* **Baseline (always available) [C2, C3].**
  * *Fitted corridor (used here):* q_k = `delay_obs_sec` + change_k(`run_remaining_sec`) + z_k·σ_age. change_k is linearly interpolated between the fitted anchors in `params.json → delay_baseline.change_quantiles_by_run_sec`. σ_age = √(σ0² + k_age·obs_age_sec) and is scaled by `early_ratio` on the early side.
  * *No-data fallback:* split normal centred on `delay_obs_sec`, with σ_late = √(σ0² + k_run·run_remaining_sec + k_age·obs_age_sec) and σ_early = 0.5·σ_late.
  * A train with no reports uses `prior_quantiles_sec`: fitted [0, 240, 1320, 4200, 15540] s.
* **ML model** (§2), used when enabled and the inputs are in range.

**Sampling.** Draw from a straight-line interpolation between the quantiles. The ends are q05 − (q25 − q05) at u = 0 and q95 + 2(q95 − q75) at u = 1, which gives a heavier late tail.

**Hard facts**, applied on top of either predictor:

| Fact | Effect |
|---|---|
| Actual time at the target is known | Fixed value (source RULE) |
| Train has passed the target, time unknown | Cut the distribution off at `observed_ts` (no later) |
| No report at the target yet, `feed_status = OK` and `silence_ratio ≤ 3` (train reporting normally) | Cut off at `as_of_ts − 60 s` (no earlier). If under 1% of the distribution remains, the train is overdue: use the cutoff + Exp(mean 120 s) |
| No early departures | D = sched + max(0, Δ) |
| Arrivals no earlier than the fitted floor **[C4]** | Δ_A ≥ `min_delay_sec` (fitted: −1800 s) |
| Train cancelled, or target stop SKIPPED | Fixed outcome |
| Leg 2 hasn't reported departure, and `as_of > sched_dep + max(0, predicted median delay) + 300 s` **[C8]** | Treated as departed |

**Transfer time T.** Lognormal.

* The 90th percentile (p90) comes from the station: `transfer_p90_by_platform_pair` in `config/corridor.json` when both platforms are known, otherwise `transfer_p90_default_sec`.
* log-σ is 0.25 when both platforms are known, 0.40 otherwise.
* Median = p90 × profile multiplier / e^(1.2816·σ), with FAST 0.8, STANDARD 1.0, STEP_FREE 1.5.
* The platform comes from live data, then the timetable, then unknown. **The dataset's platforms are synthetic** (a deterministic hash per train and station), so transfer times in the backtest are assumptions, not measurements.

**Monte Carlo.**

* N = 2,000 samples, so the sampling error is at most ±0.011.
* Draws are seeded deterministically, so the same inputs always give the same `p_miss` and sampling noise can't cause flip-flops. Leg draws are seeded by (journey_id, train_key) today. **[C12]** Plan-B candidate draws move to (train_key, stop, kind) so one sample set serves every journey in a check.
* A, D and T are treated as independent. For connections that are makeable on paper this errs toward more alerts.
* The backtest checks that the final probabilities are accurate (calibration).

**Sanity check (generic defaults, leg 2 leaves exactly on schedule):** 6-min connection, p90 transfer 4 min, platforms unknown, 20 min of running left.

| Leg-1 delay | Last report | p_miss |
|---|---|---|
| on time | 1 / 10 / 20 min ago | 0.11 / 0.18 / 0.22 |
| +2 min | 1 min ago | 0.36 |
| +3 min | 1 / 10 min ago | 0.55 / 0.55 |
| +5 min | 1 / 10 min ago | 0.94 / 0.88 |

Stale data pulls `p_miss` toward the middle and never creates certainty. These numbers are pinned by `tests/test_plan_checks.py`.

### 1.3 Patchy telemetry

| Problem | How it's handled | Where |
|---|---|---|
| Last report is old | Uncertainty grows with `obs_age_sec` | `distributions.py`, model |
| Normally sparse vs. gone quiet | `silence_ratio` = age of last report ÷ this train's own average gap between reports | `state.py`, `features.py` |
| Whole feed stale or down | Feed timestamp unchanged for 180 s, or any failed fetch → DEGRADED; 3 failed fetches → DOWN. Silence then isn't read as information (no cutoff, `feed_ok = 0`), and messages say so | `update_feed_health` |
| "It should have arrived by now" | The "no earlier than now" cutoff, applied only while the train reports normally | §1.2 |
| Reports arrive out of order or late | State only moves forward in `observed_ts`. An older report is rejected, but its actual times are still merged and still mark the stop as passed | `apply_observation` |
| Duplicate reports | Same `observed_ts` is rejected; events are safe to process twice | all functions |
| A burst of backlog after a gap | Applied in order; the newest becomes state, actual times are merged | `apply_observation` |
| One-off glitch | Debounce, hysteresis and cooldown. Debounce length tuned against the glitches in the replay feed | `policy.py` |
| Feed clock runs ahead of ours | `observed_ts` is capped at `received_ts` | `apply_observation` |

### 1.4 Alert policy

**Proposed level**, computed every check:

* **MISSED:** certain (leg 2 cancelled or skipping the interchange or destination, or leg 2 departed with `p_miss ≥ 0.5`), or `p_miss ≥ 0.95`.
* **AT_RISK:** `p_miss ≥ θ_alert(τ, W)`.
* **WATCH:** `p_miss ≥ θ_clear` (0.20).
* **OK:** otherwise.

**θ_alert(τ, W) = max(0.30, θ_near + (θ_far − θ_near)·clamp((τ − 300)/600, 0, 1) − 0.15·[W ≥ 30 min or no plan B])**, with θ_far = 0.60 (τ ≥ 15 min) and θ_near = 0.40 (τ ≤ 5 min). On this corridor W is usually ≥ 30 min, so the discount nearly always applies.

**Stored state.** `alert_state` is one of OK, WATCH, AT_RISK or ENDED. Counters track consecutive checks: `risk_streak` (AT_RISK or higher), `missed_streak` (MISSED) and `ok_streak` (OK). `cooled` means `as_of − last_notified_ts ≥ 180 s`.

**Transitions**, checked in order. A transition blocked by the cooldown is retried the next minute, not dropped.

| # | Condition | Action |
|---|---|---|
| 1 | `as_of > max(leg2_sched_dep_ts, estimated leg-1 arrival) + 3 h` **[C5]** | ENDED (EXPIRED), no message |
| 2 | Leg 1 cancelled or not stopping at the interchange | Notify LEG1_CANCELLED, then ENDED |
| 3 | Leg 2 departed and `p_miss < 0.5` | ENDED (CONNECTED), no message |
| 4 | Certain MISSED, or `missed_streak ≥ missed_confirm_evals` (2) **[C7]** | Notify MISSED with plan B (no cooldown). If there is a plan B and `replan_count < 2`: leg 2 becomes plan B, `replan_count + 1`, state OK, counters reset. Otherwise ENDED (MISSED_NO_REPLAN) |
| 5 | State OK or WATCH, proposal at AT_RISK or higher, (`risk_streak ≥ debounce` or τ ≤ 5 min), `cooled` | Notify AT_RISK; state AT_RISK |
| 5′ | State OK or WATCH otherwise | WATCH if proposal is WATCH or higher, else OK (no message) |
| 6 | State AT_RISK, `ok_streak ≥ debounce`, `cooled` | Notify RECOVERED; state OK |
| 6′ | State AT_RISK, the plan B selected now ≠ the last one notified, `cooled` | Notify BACKUP_CHANGED |
| 6″ | State AT_RISK otherwise | Stay AT_RISK. WATCH-level risk doesn't clear an alert |

**Saving a decision [C9]:** `advance_journey` writes the state and counters, `last_eval_ts`, and `version + 1`. When notifying, it also writes `notify_seq + 1`, `last_notified_kind`, `last_notified_ts` and `last_notified_backup_train_key`. When replanning, it rewrites `leg2_*`, increments `replan_count` and clears the notified plan B.

**Notification kinds:**

| kind | Sent when | Cooldown applies |
|---|---|---|
| AT_RISK | entering AT_RISK (miss %, delay, data age, plan B) | yes |
| BACKUP_CHANGED | the notified plan B is no longer valid, or a plan B appears where there was none | yes |
| RECOVERED | AT_RISK → OK | yes |
| MISSED | rule 4 ("take plan B; we're now watching it") | no |
| LEG1_CANCELLED | rule 2 | no |

**Processing the same event twice is harmless.** Every journey write requires `version = :read_version AND last_eval_ts < :as_of_ts`. A notification is an outbox item written in the same transaction as the decision.

### 1.5 Plan B: selection and checks

**Candidates [C6].** Query `ROUTE#<interchange>#<destination>` for departures scheduled between median(A) − 4 h and median(A) + 6 h, at most 12, excluding the current leg 2.

**Every check, each candidate must:** run from the interchange to the destination, in that order; not be cancelled or skip either stop; not have departed; and have `p_make = P(A + T_j + c ≤ D_j) ≥ 0.80`, using the same leg-1 arrival samples, a transfer to its own platform, and no early departure.

**Selection:** (1) the plan B already sent, if it still passes; (2) otherwise the passing candidate with the earliest estimated arrival; (3) otherwise the highest `p_make` if ≥ 0.50, flagged "risky"; (4) otherwise none ("no later direct service before HH:MM"). W = plan B's median departure − leg 2's median departure.

---

## 2. Dataset and ML plan

### 2.1 Where ML fits

| Component | Method | Why |
|---|---|---|
| How a train's delay at the target evolves under patchy reports | **ML** (LightGBM quantile regression), against the fitted baseline | Data exists; effects are nonlinear |
| Transfer time | Statistical (lognormal from station p90s) | No ground truth; a model would learn our own assumptions back |
| Facts, lifecycle, alerting | Rules | Must be explainable and testable |
| Combining them | Monte Carlo | Works with any mix of sources and scores every plan-B candidate |

Not one model predicting "missed?" directly: its labels would need real transfer times, it couldn't score plan-B candidates, and it returns one opaque number. The per-stop weather table (`train_delay_weather_16stations.parquet`) is for analysis and for fitting the baseline. It doesn't train a separate delay classifier that the risk engine never uses.

### 2.2 Data sources and file formats [C1, C10, C11]

Built by `scripts/build_indian_rail_dataset.py` (all outputs in `data/processed/`, gitignored, rebuildable):

| Source | Gives |
|---|---|
| `pjay-in/indian-railways-delays` (Hugging Face), 102 days, 2025-11-01 → 2026-02-10 | real scheduled and actual times per train and stop |
| `KoyenaChowdhury/RSTGCN` | network edge distances, station zones |
| Open-Meteo Historical Forecast API | hourly visibility, WMO fog codes, dew point, humidity, wind, pressure per station |

Files, in the plan's formats:

* **`feed_steps.jsonl`** (train split, Dec 19–22 2025 fog wave, also the demo), **`feed_steps_val.jsonl`**, **`feed_steps_test.jsonl`** (each split's 2 foggiest days): one line per minute, `{as_of_ts, fetch_ok, feed_header_ts, observations:[TrainObservation]}`. Add `"mode":"REPLAY"` and a line is IngestFn's replay input.
* **`actuals.parquet`**: `train_key, stop_seq, station_id, sched_arr_ts, sched_dep_ts, actual_arr_ts, actual_dep_ts, skipped`, plus `platform` (synthetic).
* **`journeys.parquet`**: plan fields plus `split`, `sched_slack_min`, `plan_b_count` and hub weather. 45,243 journeys; 66.6% made.
* **`train_delay_weather_16stations.parquet`**: 65,229 train-stop rows × 75 columns with weather and upstream features; chronological `split`.

`TrainObservation = {train_key, observed_ts, received_ts, cancelled, stops:[{seq, arr_delay_sec?, dep_delay_sec?, arr_actual_ts?, dep_actual_ts?, skipped, platform?}]}`

### 2.3 Patchy replay feed (replaces the synthetic simulator) [C10]

**Ground truth:** real actual times from the data. No delays are invented.

**How the reports degrade:**
* A report every 2 min carrying the delay at the last passed stop. Each train drops U(0.10, 0.40) of its reports; latency is lognormal with a median of 20 s.
* Dark periods of 6–14 min; half end in a backlog burst with original `observed_ts`. A backlog still pending when the train ends is delivered when the dark period ends.
* 1% glitches (±5–15 min, corrected by the next report).
* A 4-min feed outage twice a day.

**Passengers:** transfer time is lognormal around station p90 × profile (log-σ 0.30), plus a 10% chance of 30–120 s extra. Profiles are 25% FAST, 60% STANDARD, 15% STEP_FREE. Connections leave the interchange 5–75 min after leg 1 is scheduled to arrive.

**Known limits:** reports only come from the 16 corridor stations, so between them the delay is frozen at the last corridor stop; and platforms are synthetic. A stress set (twice the dark periods, transfers 1.5× more spread) is still to build.

### 2.4 Training table (`dataset/build_snapshots.py`)

Replays the `feed_steps*.jsonl` files through the production `apply_observation` and `build_features`.

* **One row** per (`train_key`, `target_seq`, `target_kind` ARR/DEP, `as_of_ts`), every 60 s, from 45 min before the scheduled time until the train reaches the target.
* **Label:** `label_resid_sec` = actual delay at the target − `delay_obs_sec`.
* **Features (`FEATURES_V1`, frozen in `fogmode/features.py`):** `delay_obs_sec, has_target_pred, run_remaining_sec, stops_remaining, obs_age_sec, silence_ratio, delay_trend_sec, feed_ok, target_is_dep, hour_local, is_weekend`.
* **FEATURES_V2 experiment [C14]:** V1 + `fog_severity_at_target` (IMD scale from Open-Meteo visibility at the target station's scheduled hour). It ships only if it beats V1 on validation; it also needs IngestFn to fetch weather hourly.

### 2.5 Splits and avoiding leakage

* Split by **service date** (train start date): first 70% train (to 2026-01-09), next 15% val, last 15% test. No train run appears in two splits.
* Only reports with `received_ts ≤ as_of_ts` are used, in arrival order.
* Baseline parameters, feature ranges and thresholds are fit on train (and val for thresholds). Test is used once.
* The builder checks: every report used has `received_ts ≤ as_of`; no train appears in more than one split; every label's time is after `as_of`.

### 2.6 Training, export and the ship-or-not check

**Model:** LightGBM, `objective=quantile`, α ∈ {0.05, 0.25, 0.5, 0.75, 0.95}; 31 leaves, learning rate 0.05, ≥ 100 rows per leaf, up to 1,000 trees, early stopping after 50 rounds. The 0.75 and 0.95 models are monotone +1 on `obs_age_sec` and `silence_ratio`.

**Export:** `dump_model()` → `model/delay_quantiles.json` with feature names, quantile levels, per-feature training min/max, and metrics. Evaluated at runtime by the pure-Python tree walker in `fogmode/model.py` (no ML libraries in Lambda). A parity test checks it against `booster.predict` to within 1e-6 on 1,000 validation rows.

**Ships only if, on validation:** pinball loss ≤ 0.9 × the fitted baseline's; 90% ranges cover 85–95% overall, in every staleness bucket (0–2, 2–5, 5–10, 10+ min) and when the feed is unhealthy; and the backtest is no worse than the baseline's.

**Backtest (`eval/backtest.py`):**

| Metric | Target |
|---|---|
| Missed connections warned ≥ 3 min before actual leg-1 arrival | maximize |
| Made connections that got AT_RISK or MISSED (false alarms) | ≤ 10% |
| Made connections told MISSED | ≤ 1% |
| Flip-flops (AT_RISK → RECOVERED → AT_RISK) | ≤ 2% |
| Notifications per journey | average ≤ 1.3 |
| Recommended plan B actually catchable | ≥ 95% |
| `p_miss` calibration error | ≤ 0.05 |

On this corridor a third of connections are missed, against roughly 1 in 10 assumed for a commuter network. Re-check whether these targets are reachable before tuning against them.

**Threshold tuning:** grid θ_far {0.5, 0.6, 0.7} × θ_near {0.3, 0.4, 0.5} × debounce {1, 2, 3} × cooldown {120, 180, 300} s. Pick the setting that warns about the most missed connections while meeting the other targets on val, and write it to `params.json`. `assess_risk` runs once per journey-minute; only `apply_policy` + `advance_journey` run per grid point. `missed_confirm_evals` is not in the grid [C7].

### 2.7 At runtime

For each train and target stop, in order: (1) hard facts → RULE; (2) no reports yet → fitted prior (BASELINE); (3) model enabled, loaded, all features in training range → model quantiles, sorted (MODEL); (4) otherwise → fitted baseline (BASELINE). Then the §1.2 hard facts, then Monte Carlo. If the model fails to load, that container uses BASELINE and emits a metric.

---

## 3. Architecture

```
EventBridge Scheduler (1 min, only if LiveFeedEnabled) ──{"mode":"LIVE"}──┐
sim/replay.py (demo, N× speed) ──────────────{"mode":"REPLAY"}────────────┤
                                                                          ▼
(live rail feed, when one exists) ──▶ IngestFn ──▶ DynamoDB: TRAIN#…/STATE, FEED#…/HEALTH
                          │ PutEvents TelemetryIngested
                          ▼
                    fogmode-bus ──[fogmode-evaluate-on-ingest]──▶ EvaluateFn
                                                                   │ assess_risk → apply_policy → advance_journey
                                                                   ▼
                 TransactWrite: JOURNEY#…/META (+ JOURNEY#…/NOTIFY#nnnn when notifying)
                                                                   │ DynamoDB stream
                                                                   ▼
                 fogmode-outbox-pipe (filter: INSERT of NOTIFY#) ──▶ ConnectionAlertDecided
                                                                   ▼
                    fogmode-bus ──[fogmode-notify-on-alert]──▶ NotifyFn ──▶ SNS fogmode-alerts ──▶ email/SMS
                         └──[fogmode-audit-log]──▶ CloudWatch Logs /aws/events/fogmode-audit

fogmode CLI / frontend ──SigV4──▶ JourneyApiFn (Function URL, AWS_IAM) ──▶ JOURNEY, USER items + SNS Subscribe
```

**Why a fixed one-minute check:** silence is a signal. Risk changes as time passes even when no data arrives, so every active journey is re-checked after each ingest.

### 3.1 Resources (`template.yaml`)

| Resource | Settings |
|---|---|
| DynamoDB `fogmode` | `pk`/`sk`, on-demand, `gsi1` (`gsi1pk`/`gsi1sk`, ALL), stream NEW_IMAGE, TTL on `expires_at` |
| Event bus | `fogmode-bus` |
| Schedule | `fogmode-ingest-every-minute`, only when `LiveFeedEnabled`, no retries |
| Rules | `fogmode-evaluate-on-ingest`, `fogmode-notify-on-alert`, `fogmode-audit-log` (with a log-group resource policy) |
| Pipe | `fogmode-outbox-pipe` |
| SNS | `fogmode-alerts` |
| DLQ | `fogmode-dlq` (SQS) with a queue policy for EventBridge, shared by the pipe, the rules and the async failure destinations of EvaluateFn and NotifyFn |
| Optional | S3 raw archive (30-day expiry), SSM feed key, Bedrock (`BedrockEnabled`, email text only) |
| Parameters | `LiveFeedEnabled`, `ModelEnabled`, `BedrockEnabled`, `FeedUrl`, `FeedApiKeyParam`, `CorridorRouteIds` |

Runtime dependencies: boto3 only, plus `gtfs-realtime-bindings` if a GTFS-RT feed is used. Dev: SAM CLI, pandas, pyarrow, LightGBM, matplotlib, pytest, jsonschema.

### 3.2 Events and rules

```json
{ "source": "fogmode.ingest", "detail-type": "TelemetryIngested",
  "detail": { "schema_version": 1, "ingest_run_id": "indian-railways-ntes#1766066040", "mode": "REPLAY",
              "feed_id": "indian-railways-ntes", "as_of_ts": 1766066040, "feed_status": "OK",
              "trains_updated": 14, "trains_rejected_stale": 2 } }

{ "source": "fogmode.outbox", "detail-type": "ConnectionAlertDecided",
  "detail": { "journey_id": "j_3f9c2a71b0de", "user_id": "alice", "notify_seq": 2,
              "idempotency_key": "j_3f9c2a71b0de#2", "kind": "AT_RISK" } }
```

| Rule / target | Retries and failures |
|---|---|
| evaluate-on-ingest → EvaluateFn | events up to 120 s old, 2 retries, then DLQ (old checks are worthless) |
| notify-on-alert → NotifyFn | up to 900 s old, 2 function retries, then DLQ |
| audit-log → CloudWatch Logs | — |
| outbox pipe | stream from LATEST, batch 1, 10 retries, then DLQ |

JSON Schemas for both events are in `schemas/`; unit tests validate every producer against them.

### 3.3 Lambda functions

* **JourneyApiFn** (Function URL, AWS_IAM, 10 s). `POST /journeys` validates the body (≤ 4 KB, `user_id` `^[a-z0-9_-]{3,32}$`, email or E.164 contact, profile, `service_date` YYYYMMDD, `sched_dep_local` HH:MM IST, valid JSON object). It then finds each leg's train via ROUTE within ±60 s, checks leg 2 starts where leg 1 ends with slack 0–3 h, creates the journey with `attribute_not_exists(pk)`, and subscribes the contact. `GET /journeys/{id}` returns state and notification history; `DELETE` cancels. `journey_id = "j_" + sha256(user_id|leg1_train_key|leg2_train_key)[:12]`.
* **IngestFn** (concurrency 1, 50 s). Reads the feed (LIVE) or the step (REPLAY), batch-reads STATE, applies `apply_observation` with a conditional write, updates FEED health, and publishes `TelemetryIngested` even when the fetch failed.
* **EvaluateFn** (concurrency 1, 60 s, 1024 MB). Queries `gsi1` for `ACTIVE` with `gsi1sk <= "<as_of_ts:010d>#~"`, batch-reads trains and stations, queries ROUTE for candidates, then runs `assess_risk` → `apply_policy` → `advance_journey`. Writes conditionally, or as a transaction with the outbox item. Reuses candidate samples across journeys [C12].
* **NotifyFn** (15 s). Claim → supersede check → render (template SMS; template or Bedrock email [C13]) → SNS publish → SENT.

### 3.4 DynamoDB (single table `fogmode`)

| Item | Key | Main attributes | Writers |
|---|---|---|---|
| Journey | `JOURNEY#<id>` / `META` | legs, `interchange_station_id`, `dest_station_id`, `monitor_from_ts`, `replan_count`, `gsi1pk = ACTIVE`, `gsi1sk = <monitor_from_ts:010d>#<id>`, `alert_state`, `version`, `last_eval_ts`, `end_reason`, latest assessment (`p_miss`, `p_miss_source`, `tau_sec`, `slack_p50_sec`, `leg1_delay_p50_sec`, `leg1_obs_age_sec`, `backup_train_key`, `backup_p_make`), streaks, notify tracking | JourneyApiFn, EvaluateFn |
| Notification (outbox) | `JOURNEY#<id>` / `NOTIFY#<seq:04d>` | `journey_id, user_id, notify_seq, idempotency_key, kind, decided_as_of_ts, payload, delivery_status, claim_ts, attempts, sent_ts, sns_message_id` | EvaluateFn, NotifyFn |
| User | `USER#<id>` / `PROFILE` | contact, `sns_subscription_arn` | JourneyApiFn |
| Train schedule | `TRAIN#<key>` / `SCHED` | `service_date, route_id, headsign, stops[]` | `load_timetable.py` (from `actuals.parquet`) |
| Train state | `TRAIN#<key>` / `STATE` | `observed_ts, received_ts, obs_count, cancelled, delay_sec, ref_seq, prev_delay_sec, update_gap_ewma_sec, last_passed_seq`, per-stop maps, `skipped_seqs` | `load_timetable.py`, IngestFn |
| Station | `STATION#<id>` / `META` | `name, tz, transfer_p90_default_sec, transfer_p90_by_platform_pair` | `load_timetable.py` (from `corridor.json`) |
| Route index | `ROUTE#<from>#<to>` / `<sched_dep_ts:010d>#<train_key>` | `train_key, from_seq, to_seq, sched_dep_ts, sched_arr_ts` | `load_timetable.py` |
| Feed health | `FEED#<id>` / `HEALTH` | `status, consecutive_failures, last_success_ts, last_header_ts, last_header_change_ts` | IngestFn |

Access patterns, conditional writes, and TTL (`expires_at` = real clock + 3 days on every write except STATION and FEED; never schedule-based, so a replayed past date isn't deleted) are as in the original plan. IngestFn and EvaluateFn run one at a time; every update is conditional. To scale later, shard `gsi1pk` into `ACTIVE#0..N-1`.

### 3.5 SNS and delivery

One subscription per user contact, filtered on `{"user_id":["<id>"]}`. NotifyFn: (1) claim, if PENDING or SENDING with a claim older than 60 s; (2) supersede AT_RISK, BACKUP_CHANGED or RECOVERED if the journey's `notify_seq` is newer; MISSED and LEG1_CANCELLED are always sent; (3) publish per-channel text with attributes `user_id, kind, journey_id`; (4) mark SENT. Messages say "last live update N min ago" when the report is ≥ 180 s old, say "live data unavailable" when the feed isn't OK, mark a risky plan B "tight, about X%", and show times in IST. Delivery is at least once.

Example SMS: `Fog Mode: 11:40 connection at Kanpur at risk (55% miss). Train ~38 min late, last update 8 min ago. Plan B: 13:05 plat 4, arr 14:30.`

### 3.6 Observability and security

One structured log line per journey per check. Embedded-format metrics: `FeedStatus, TrainsUpdated, TrainsRejectedStale, JourneysEvaluated, EvalDurationMs, PMissSource`, and notifications by kind. Alarms on: DLQ not empty, IngestFn errors, feed DOWN ≥ 5 min, no EvaluateFn run for 3 min, EvaluateFn > 30 s. No public endpoint; contacts live only in USER items and SNS; logs carry `user_id` only; least-privilege roles.

### 3.7 Parameters

`model/params.json` is the single home for every threshold. Values as now committed; the full fitted table lives in the file:

```json
{
  "policy": { "theta_clear": 0.20, "theta_alert_far": 0.60, "theta_alert_near": 0.40,
              "tau_far_sec": 900, "tau_near_sec": 300, "long_wait_sec": 1800,
              "theta_consequence_discount": 0.15, "theta_alert_floor": 0.30, "theta_missed": 0.95,
              "debounce_evals": 2, "missed_confirm_evals": 2, "cooldown_sec": 180,
              "backup_min_p_make": 0.80, "backup_risky_min_p_make": 0.50, "max_replans": 2,
              "expire_after_sec": 10800, "monitor_lead_sec": 900 },
  "risk": { "mc_samples": 2000, "door_close_margin_sec": 30, "report_lag_allow_sec": 60,
            "silence_ratio_trust_max": 3.0, "overdue_tail_mean_sec": 120, "end_grace_sec": 300,
            "candidate_window_before_sec": 14400, "candidate_window_after_sec": 21600, "candidate_limit": 12 },
  "delay_baseline": { "sigma0_sec": 45, "k_run": 8.0, "k_age": 24.0, "early_ratio": 0.5,
                      "min_delay_sec": -1800, "prior_quantiles_sec": [0, 240, 1320, 4200, 15540],
                      "change_quantiles_by_run_sec": "[[run_sec, [q05..q95]], …] fitted by train/fit_baseline.py" },
  "transfer": { "log_sigma_known": 0.25, "log_sigma_unknown": 0.40,
                "profile_multiplier": { "FAST": 0.8, "STANDARD": 1.0, "STEP_FREE": 1.5 } },
  "ingest": { "feed_stale_after_sec": 180, "feed_down_after_failures": 3,
              "gap_ewma_alpha": 0.3, "gap_ewma_init_sec": 120 },
  "retention_sec": 259200
}
```

**Time rule:** decisions use only `as_of_ts`. The real clock is used only for TTL and NotifyFn's 60 s claim.

---

## 4. Implementation phases

About 27 hours for one person. With four people, follow the ownership table in [architecture.md](architecture.md).

| Phase | Build | Verify |
|---|---|---|
| **0 Setup** | `config/corridor.json`, `params.json`, `template.yaml`, SAM CLI | `sam validate --lint`, `sam deploy`; TTL and stream present; EventBridge can write to the DLQ and the audit log; a test email arrives |
| **1 Timetable + journeys** | `scripts/load_timetable.py` (from `actuals.parquet` + `corridor.json`), `store.py` converters, JourneyApiFn, `scripts/fogmode_cli.py` | bad input → 400; the same journey twice → same id; `gsi1` finds it; the subscription confirmation arrives |
| **2 Ingestion** | Indian-rail replay adapter, `apply_observation`, `update_feed_health`, IngestFn (REPLAY; LIVE once a feed is chosen) | unit tests for stale, duplicate, clock skew, DEGRADED, DOWN; one event per minute in the audit log; a broken feed → DOWN, events keep flowing |
| **3 Risk + policy** | `features`, `distributions`, `assess_risk`, `select_backup`, `apply_policy`, `advance_journey`, EvaluateFn with outbox and candidate reuse | policy tests (glitch, flip-flop, near deadline, MISSED rules, replan, plan-B stability, ending); §1.2 table; re-sending the same event changes nothing |
| **4 Delivery** | pipe, rules, NotifyFn, DLQ, alarms | one NOTIFY → one email; re-sent event → no second email; removing `sns:Publish` → DLQ + alarm; every SMS ≤ 160 chars |
| ✅ **MVP** | end to end on the fitted baseline, in replay | |
| **5 Data + backtest** | `build_patchy_feed_steps` (done), `build_snapshots.py`, `fit_baseline.py` (done; add fog split and k_age), `backtest.py` | leakage checks; baseline coverage per staleness bucket; val metrics vs targets, shortfalls written down |
| **6 ML** | `train_delay_model.py`, export, walker parity, FEATURES_V2 experiment | parity ≤ 1e-6; out of range → BASELINE; replay logs show `p_miss_source = MODEL` |
| **7 Demo** | demo stack (`LiveFeedEnabled=false`), `sim/replay.py --assert`, dashboard, frontend, README | S1–S4 pass twice in a row; demo under 4 min at 20× |

**Demo scenarios**, taken from real journeys in the Dec 19–22 2025 fog wave and saved with their expected notification sequences:

| Scenario | Setup | Expected |
|---|---|---|
| S1 Clean run | leg 1 slightly late, generous connection | none |
| S2 Fog | leg 1 late, then reports go dark (feed healthy); a backlog later shows it recovered | AT_RISK with "last update N min ago", then RECOVERED |
| S3 Clear miss | leg 1's delay keeps growing | AT_RISK, then MISSED with plan B; ends CONNECTED on plan B |
| S4 Cascade | plan B becomes uncatchable; an earlier train running hours late becomes catchable | AT_RISK, BACKUP_CHANGED, MISSED; ends CONNECTED |

Failure drills: a single glitch → nothing sent; a feed outage → silence alone triggers nothing and messages mention stale data; duplicate events → no duplicate messages; an SNS failure → DLQ.

---

## 5. Open decisions and risks

* **No live Indian Railways feed.** The demo is replay. Going live needs a feed source and an adapter that emits `TrainObservation`.
* **SMS in India** needs DLT sender registration on top of the SNS sandbox. Use email as the channel you can rely on.
* **Transfer times and platforms are assumptions.** Platforms in the dataset are synthetic, and there's no public data on how long transfers take. The design uses conservative p90s and tests against more spread than it assumes. Later, a "made it / missed it" reply could calibrate each station.
* **Reports only at corridor stations.** Between the 16 stations the replay's delay is frozen. Rebuilding the feed from every stop in the source data would give the model richer patchiness to learn from.
* **Base miss rate.** About 33% of the generated connections are missed (with synthetic transfers). The backtest targets were written for a network where misses are rare; check them before tuning.
* **Whether a silent train is stuck or just not reporting depends on the network.** That's why the baseline only widens uncertainty, and only a model trained on this corridor's data may learn to shift the estimate later.
