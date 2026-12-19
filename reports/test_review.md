# Test review: model training, validation, testing and security (2026-12-18)

Scope: `pipeline/build_rows.py`, `train/*`, `eval/evaluate.py`, `model/*`, the four Lambda handlers and `template.yaml`, as
received from the teammate (commit `421935f`). All 45 tests pass after the fixes below (the 6 AWS handler tests had
been skipping because `moto` was not installed: run `pip install -r requirements.txt`).

## 1. What was checked and holds

| Check | Result |
|---|---|
| Splits by journey date, no date in two splits | OK (`test_no_date_in_two_splits`) |
| Every label after `as_of`; no newer report of the same run before `as_of` | OK (tests + code: `times < next report`) |
| Weather from the hour containing `as_of`; `fog_hours_12h` and `precip_3h` are trailing windows | OK |
| `network_delay_60m` uses only other runs' earlier reports | OK (brute-force test) |
| `recent_delay_j` uses days d-10..d-4 only | OK |
| B1 tables fitted on training rows only | OK |
| Early stopping, gates, Ridge alpha and model choice use validation only; test scored once, after | OK |
| Serving features equal training features (`test_features.py`); Lambda tree walker equals LightGBM (`test_parity.py`) | OK |
| Export is reproducible | OK: re-running `train/export.py` gives byte-identical `delay_q*.json`, `meta.json`, `b1.json` |

## 2. Findings

| # | Severity | Finding | Status |
|---|---|---|---|
| F1 | **High (security)** | `JourneyApiFn` took `user_id` from the request body. Any caller could register with someone else's `user_id`: their email was then subscribed with that user's SNS filter and received that user's alerts, and they could GET or DELETE that user's journeys (journey ids are a hash of guessable fields). | **Fixed.** The owner is now a hash of the SigV4-signed caller (Cognito identity id, else IAM ARN). The body `user_id` is ignored. GET/DELETE of another caller's journey → 404. Unsigned → 401. Test: `test_journeys_belong_to_the_signed_caller` |
| F2 | Medium (security) | Wrong JSON types (list email, dict profile, `true` train number), bad base64 or bad UTF-8 gave a 500 crash | **Fixed:** 400 with a message. Tested |
| F3 | Medium (security) | `model/b1_tables.pkl` was committed and loaded with `pickle.load`. Loading a pickle can run any code, and model files get passed between teammates. The file itself was inspected without loading it and is benign (pandas/numpy only). | **Fixed:** stored as `model/b1_{pair,type_bucket,bucket}.parquet`. B1 predictions identical on all 202,221 val rows |
| F4 | **High (model)** | On test the shipped LGBM-V2 is **not reliably better than B1**: MAE 30.9 vs 31.5 (+2.0%), 95% bootstrap interval over test dates **[−4.6%, +6.6%]**, worse than B1 on 11 of 20 days. On CNB targets (what the app uses): +3.2% [−3.8%, +7.8%]. B1 also has higher category accuracy on test (0.649 vs 0.609). | Open: see §3 |
| F5 | Medium (model) | The ship gate (≥ 10% better than the best baseline) is met by a point estimate only. On validation the gain is +12.1% but its 95% interval is [+2.4%, +19.0%]; on CNB targets [−0.8%, +16.4%]. One 18-day validation window both early-stops the models and decides the gates, so the gain is optimistic. | Open: see §3 |
| F6 | Low (model) | q10–q90 coverage is 76.7% on test (target 80%, accepted 75–85%). It passes, but at the low edge: intervals are a little narrow, so `p_miss` is slightly overconfident. | **Fixed (19 Dec):** split conformal on validation widens q10/q90 by 0.57 min each side (`meta.json` `interval_widen_min`; the median is unchanged). Validation 78.4% → 80.0%; **test 76.7% → 79.1%** (fog rows 77.9%, clear 79.3%). Applied in Lambda and the backtest; tested in `test_parity.py` |
| F7 | Low (process) | The "challenger must beat LightGBM by ≥ 1%" rule was added after seeing the XGBoost near-tie (the report says so). Harmless here (0.1% gap), but rules should be fixed before results. | Noted |
| F8 | Low (repro) | `train/export.py` and `compare_models.py` read `model/lgbm_v2_q*.txt`, which are untracked. A fresh clone cannot re-export. Running `python train/export.py` directly would also fail on its new import. | **Fixed:** import fixed and `model/lgbm_v*_q*.txt` committed |

## 3. Recommended before the next step

1. **F4/F5: replace the single validation window with rolling-origin folds** (e.g. 1–14 Dec, 15–31 Dec, 1–18 Jan, each with a
   4-day gap after training) and add a bootstrap interval to the gate: ship LightGBM only if the lower end of its gain over
   B1 is above 0. The earlier fold preview showed the largest gain came from inputs this version does not have: the last 3
   completed runs over the same stops (`last3_delta_ij`) and the corridor's 24 h delay level. Those are the first inputs
   to add.
2. **Until then, keep B1 as a first-class fallback**: the app already falls back to it when an input is out of range. It
   is as good as the model on the test period.
3. ~~F6: widen q10/q90 by a constant fitted on validation~~ Done (see F6).
4. Do not re-tune anything on the test set: it has now been looked at.
