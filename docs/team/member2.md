# Member 2: dataset building, model training and evaluation

**Goal:** a delay model the app can trust. Given a train's latest report at station i, predict the change in delay by a later station j (Δ, minutes) as q10 / q50 / q90, and prove it beats the baselines. Ship it as JSON files that a pure-Python tree walker in Lambda can read.

**You own:** `train/`, `eval/evaluate.py`, `fogmode/model.py`, `tests/test_parity.py`, `reports/eda.md`, `reports/model_report.md`, `model/`.
**Read first:** design.md §5 (rows and inputs), §6 (models, metrics, gates, export), [DATA_VALIDATION.md](../DATA_VALIDATION.md).

**Dataset (with Member 1, done):** you built the training dataset together: `pipeline/prepare.py` and `pipeline/build_rows.py` turn the raw reports, schedules and weather into one row per (run, observed stop, target stop), with the leakage checks in `tests/test_leakage.py`.

## What's ready for you

- `data/processed/rows_{train,val,test}.parquet`: 1,055,393 rows, one per (run, observed stop i, target stop j).
- Label `label_delta` = delay_j − delay_i; `delay_j` for absolute metrics; `j_is_hub` marks CNB targets.
- Every candidate input is already a column. The lists are in `fogmode/features.py`: `FEATURES_V1`, `WEATHER_FEATURES`, `EXTRA_GROUPS`, `FEATURES_V3` (starting candidate), `FEATURES_ALL`, `CATEGORICAL`.
- Leakage is tested (`tests/test_leakage.py`). You don't need to rebuild rows unless an input changes.
- Preview result (design.md §6.5), mean MAE over 3 fog-season folds: B0 43.1 · V1 36.6 · **V3 31.8** · V2 37.8 (weather alone hurts).

## Tasks, in order

| # | Task | Done when |
|---|---|---|
| 1 | **EDA** (Phase 3): answer the 6 questions in design.md §9 Phase 3, with a chart and one-line answer each. Add 2 that matter now: how Δ changes week by week in fog season (the regime shift), and the error of `last3_delta_ij` vs `recent_delta_ij` | `reports/eda.md` with charts in `reports/fig/` |
| 2 | **Fold runner** in `eval/evaluate.py`: the 3 rolling folds of design.md §6.3 rule 0 (train ≤ window start − 4 days; windows 1–14 Dec, 15–31 Dec, 1–18 Jan). Never reads `rows_test` | Prints MAE per fold and the mean for any input list |
| 3 | **Baselines** in `train/baselines.py`: B0 (Δ = 0) and B1 (historical q10/q50/q90 of Δ per (train, i, j), with the two fallbacks from design.md §6.1). Fit B1 on training dates only | B0 and B1 MAE per fold |
| 4 | **Group gate** (§6.3 rule 0): start from V1 and add groups greedily. Keep a group if the mean fold MAE drops ≥ 1% **and** it drops in ≥ 2 of 3 folds. Include the weather group as a candidate | Final input list recorded in the report; update `FEATURES_V3` if it differs |
| 5 | **Ridge** (§6.1): V1 inputs, one-hot `type_code`, standardised, missing → 0 plus a flag, α from {0.1, 1, 10} | Reported for comparison only |
| 6 | **LightGBM**: q0.1 / q0.5 / q0.9 on the chosen inputs, settings from `config/params.json` → `model`, early stopping on validation. `type_code` and `j_zone` categorical. Sort the three predictions so they can't cross | Three boosters |
| 7 | **Gates** (§6.3 rules 1–2) with **bootstrap 95% intervals over dates** (1,000 resamples): weather check, then LGBM* ≥ 10% better than the better of B0/B1, with the interval of the gain above 0. Otherwise B1 ships | Decision written in the report |
| 8 | **Test set, once**, after the decision is frozen: every metric in §6.2 (MAE overall and CNB-only, RMSE, R² on Δ, category accuracy and macro-F1 on predicted delay at j with bins ≤15 / 16–60 / 61–180 / >180, q10–q90 coverage, breakdowns by `stops_ahead`, `type_code`, fog, top 10 stations, week) | `reports/model_report.md`, good or bad |
| 9 | **Export** (`train/export.py`): contract C1 in [README.md](README.md): `delay_q*.json`, `meta.json` (features in order, category lists, training min/max per input), `b1.json` | Files in `model/` |
| 10 | **Tree walker** (`fogmode/model.py`): ~30 lines walking `dump_model()` JSON, including categorical splits and missing values (`default_left`, `missing_type`). Returns None if any input is outside its training range | `tests/test_parity.py`: walker vs `booster.predict` within 1e-6 on 1,000 validation rows |

## Edge cases you must handle

- **Categories in validation/test that training never saw** (a `j_zone` value): use the training category list from `meta.json`; unseen → missing.
- **Missing inputs** (up to 15% for `delay_trend_3`): LightGBM handles them. The walker must follow `default_left` exactly the way LightGBM does, or parity fails.
- **Quantile crossing:** sort the three outputs, both at training-evaluation time and in the walker caller.
- **Coverage target 80%** (75–85%). If q10–q90 is too narrow on the fog folds, report it; don't widen silently.
- **Rows aren't independent:** many rows per run, so bootstrap over **dates**, not rows.
- **Category accuracy** is on predicted *delay at j* (delay_i + q50), not on Δ.

## You hand over

- To **Member 3**: the model files (C1) and `fogmode/model.py`. Until then, Member 3 uses B1 or a stub returning B0.
- To **Member 4**: headline numbers and 3–4 charts for the README and the demo.
