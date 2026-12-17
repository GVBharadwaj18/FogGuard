# Progress so far

Status as of 2026-12-17, checked against [FINAL_PLAN.md](FINAL_PLAN.md). Next actions are in [NEXT_STEPS.md](NEXT_STEPS.md).

**In one line:** the dataset and the pure decision core (`fogmode/`) are built and tested. The four Lambdas are skeletons that don't touch DynamoDB, EventBridge or SNS yet. Nothing has been deployed.

## 1. Dataset (done, rebuildable)

`python scripts/build_indian_rail_dataset.py` caches raw downloads in `data/raw/` and writes `data/processed/` (both gitignored).

| File | Contents |
|---|---|
| `train_delay_weather_16stations.parquet` / `.csv` | 65,229 train-stop rows × 75 columns: 21,863 runs of 474 trains at 16 stations, 2025-11-01 → 2026-02-10. Real scheduled and actual times plus hourly weather and upstream features. Split by date: train 44,752 / val 9,901 / test 10,576 |
| `actuals.parquet` | the same 65,229 stops in the plan's `actuals` format (+ synthetic `platform`) |
| `journeys.parquet` / `.csv` | 45,243 two-leg journeys at 12 interchanges, 66.6% made (train 66.8%, val 64.5%, test 67.5%) |
| `feed_steps.jsonl` | patchy minute-by-minute replay, Dec 19–22 2025 fog wave (train split, also the demo) |
| `feed_steps_val.jsonl`, `feed_steps_test.jsonl` | the same for each split's 2 foggiest days (val: 2026-01-08, 2026-01-17; test: 2026-01-30, 2026-02-03) |
| `dataset_summary.json` | machine-readable summary |

What the real data says (used to correct the plan; see FINAL_PLAN C2–C6, C14):

| Fact | Value |
|---|---|
| Arrival delay, all stops | median 23 min, q95 251 min; 8.5% > 3 h late; 1.6% > 2 min early (min −72 min) |
| Delay change over ~45 min of running | q05 −8 / median +8 / q95 +49 min |
| Median delay change between stops, fog (visibility < 500 m) vs clear | +37 min vs +6 min |
| Mean delay at stop, fog (< 500 m) vs clear (≥ 1000 m) | 126 min vs 54 min |
| Journeys with no direct alternative within 4 h | 27% |

**Synthetic parts (say so in any demo or report):** platforms (deterministic hash per train and station), transfer times (lognormal around station p90s), and how reports degrade (drops, dark periods, glitches, outages). Delays and timetables are real.

## 2. Code status

| Area | Status | Notes |
|---|---|---|
| `fogmode/types.py`, `params.py`, `model/params.json` | ✅ done | `params.json` holds the fitted baseline (from `train/fit_baseline.py`) |
| `fogmode/state.py` (`apply_observation`, `update_feed_health`) | ✅ done, tested | |
| `fogmode/features.py` (`FEATURES_V1` frozen) | ✅ done | |
| `fogmode/distributions.py` | ✅ done | fitted change-table baseline + split-normal fallback, hard facts, lognormal transfer |
| `fogmode/risk.py` (`assess_risk`, `select_backup`) | ✅ done, tested | reproduces the plan's §1.2 table to ±0.01. Needs candidate-sample reuse for 1,000 journeys (C12) |
| `fogmode/policy.py` (`theta_alert`, `apply_policy`, `advance_journey`) | ✅ done, partly tested | glitch, flip-flop and plan-B stability tests still to write |
| `fogmode/model.py` (tree walker, range guard) | ✅ written, untested | no exported model exists yet to run a parity test against |
| `fogmode/adapters/` (GTFS-RT, Indian-rail replay) | ✅ replay works; GTFS-RT untested | no live Indian feed (C1) |
| `fogmode/store.py` | ⚠️ key builders only | item converters still to write |
| `fogmode/weather.py`, `bedrock_explainer.py` | ✅ written | weather is not yet used at runtime; Bedrock off by default, email only |
| `functions/journey_api` | ⚠️ validation only | input checks done; no ROUTE lookup, write or SNS subscribe |
| `functions/ingest` | ⚠️ in memory | applies observations to empty states; no DynamoDB, no PutEvents |
| `functions/evaluate` | ❌ stub | |
| `functions/notify` | ⚠️ preview only | no claim, supersede or publish |
| `template.yaml` | ✅ written, never validated | SAM CLI isn't installed |
| `schemas/` | ✅ both events | |
| `train/fit_baseline.py` | ✅ done | fog and clear split still to add |
| `dataset/build_snapshots.py`, `train/train_delay_model.py`, `eval/backtest.py`, `sim/replay.py` | ⚠️ skeletons | they run and print, but don't produce the plan's outputs yet |
| `frontend/` | ⚠️ form skeleton | needs an auth decision (NEXT_STEPS §0) |

## 3. What was built first (Antigravity session)

* Downloaded and joined the three sources, fixed millisecond timestamps and IST hour alignment, and built all the data files.
* Created the repo layout, the pure core, four Lambda skeletons, the SAM template, schemas and 5 smoke tests.

## 4. Alignment pass against the plan (this session)

Bugs and gaps fixed in code:

| Fix | Where |
|---|---|
| Added `advance_journey`: nothing was writing counters, `last_notified_*` or the plan-B switch back to the journey, so BACKUP_CHANGED would have re-fired every cooldown | `fogmode/policy.py` |
| Leg 2 "treated as departed" now uses the predicted median; with the cut-off median it could never fire (C8) | `fogmode/risk.py` |
| Expiry measured from max(leg 2 scheduled departure, leg 1 estimated arrival) (C5) | `fogmode/policy.py` |
| MISSED confirmation has its own `missed_confirm_evals`, outside the tuning grid (C7) | `policy.py`, `params.json` |
| Late backlog reports with actual times now mark the stop as passed | `fogmode/state.py` |
| Fitted baseline: delay-change table, prior, early-arrival floor (C2–C4) | `train/fit_baseline.py`, `distributions.py`, `params.json` |
| Plan-B window widened to −4 h / +6 h (C6) | `params.json` |
| Journey API: malformed JSON or a non-object body returned 500, now 400; `service_date` and `sched_dep_local` are checked | `functions/journey_api/app.py` |
| SMS always uses the template; Bedrock is limited to email (C13) | `functions/notify/app.py` |
| EventBridge couldn't write to the DLQ or the audit log group (no resource policies) | `template.yaml` |
| EvaluateFn and NotifyFn had no async retry limits or failure destination | `template.yaml` |
| Dropped journeys where leg 1 continues to the destination (−15%) (C11) | dataset script |
| A pending backlog was lost when a train ended during a dark period | dataset script |
| Replay files for val and test, so the ML check has held-out days (C10) | dataset script |
| Training stub pointed at the per-stop weather table instead of the plan's snapshot table; removed the unused `xgboost` and `scikit-learn` | `train/train_delay_model.py`, `requirements-dev.txt` |

## 5. Verified

* `python -m unittest discover -s tests -v`: 13 tests pass (5 smoke + 8 plan checks, including the §1.2 table).
* `python -m sim.replay --limit 3`, `python -m dataset.build_snapshots`, `python -m eval.backtest`: run against the rebuilt data.
* `python train/fit_baseline.py`: writes the fitted baseline into `params.json`.
* Not verified: `sam validate` / deploy (SAM CLI isn't installed), the GTFS-RT adapter, the model walker, anything touching AWS.
