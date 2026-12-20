# Member 3: core logic (live features, connection risk, alert policy, backtest)

**Goal:** the decision engine. Every 5 simulated minutes, for each journey: work out the delay distribution of both trains at Kanpur Central (CNB), the chance of missing the connection (`p_miss`), whether to email, and the best plan B. Then prove on recorded data that the alerts are useful.

**You own:** `fogmode/features.py` (`build_features`), `fogmode/quantiles.py`, `fogmode/risk.py`, `fogmode/policy.py`, `eval/backtest.py`, `eval/pick_demo.py`, `tests/test_quantiles.py`, `tests/test_policy.py`, plus a new `tests/test_features_parity.py`.
**Read first:** design.md §5.2–5.3 (inputs), §7.1 (risk), §7.2 (policy and plan B), §7.6 (backtest), contracts C1 and C2 in [README.md](README.md).

All code here is **pure**: no AWS, no clock. `as_of` and `params` are always arguments, so the backtest and the Lambdas run exactly the same code.

## Tasks, in order

| # | Task | Done when |
|---|---|---|
| 1 | **`build_features`** (live version, one row): same values as `pipeline/build_rows.py` for every input in `FEATURES_ALL`, from the RUN / SCHED / CONTEXT dicts of contract C2 | `tests/test_features_parity.py`: for 1,000 validation rows, rebuild the dicts from `stops.parquet` / `reports.parquet` / `weather_hourly.parquet` and match every input (exact, or 1e-9 for floats). **Without this, the model sees different inputs live than in training.** |
| 2 | **`quantiles.py`**: `seed_from(*parts)` = first 8 bytes of sha256 (never `hash()`); `sample(q10, q50, q90, n, seed)` = the piecewise-linear inverse CDF of design.md §7.1 (heavier late tail), clipped to [−120, 1440] | `test_quantiles.py`: same seed gives the same samples; ~10% / 50% / 90% of samples below q10 / q50 / q90 |
| 3 | **`risk.delay_dist_at_cnb`**: the 4 cases of §7.1 (reported at CNB → exact; passed CNB unreported → first later report; report before CNB in window → model Δ + delay_i, falling back to B1 when the model returns None; nothing usable → prior) | Unit test per case |
| 4 | **"Not arrived yet" rule** (§7.1, review R2): if a train hasn't reached CNB, raise any sample before the current time to the current time + 1 min. Same for leg 2's departure | Test: an overdue, silent leg 1 gives a **higher** `p_miss` than without the rule |
| 5 | **`risk.p_miss`**: N = 2,000; A = leg 1 arrival; D per §7.1 (origin vs pass-through with the 2-min minimum stop); made when A + 15 ≤ D | Same inputs → same `p_miss`, to the last digit |
| 6 | **`risk.select_plan_b`**: candidates run that date, stop at CNB then at the destination, leave within 6 h after leg 2; reuse leg 1's samples; earliest with `p_make` ≥ 0.80, else None | Test: no candidate → None; picks the earliest qualifying train |
| 7 | **`policy.apply_policy`**: rules 1–6 of §7.2 in order. State OK / AT_RISK / ENDED, 2-tick debounce, RECOVERED below 0.20 for 2 ticks, 30-min cooldown, MISSED sent at once | `test_policy.py`: one bad tick sends nothing; MISSED at once; RECOVERED needs 2 calm ticks; cooldown holds; ENDED is final; "D known" ≠ "leg 2 has left" for a pass-through train |
| 8 | **Backtest** (`eval/backtest.py`): journeys and replay per §7.6 on **validation**; pick θ_alert from {0.40, 0.50, 0.60}; write it to `config/params.json`. Then test **once** | `reports/backtest_report.md`: alerted misses, false alarms ≤ 15%, emails/journey ≤ 1.5, plan B catchable ≥ 90%, calibration error ≤ 0.05. Also broken down by **minutes since the last report** (limitation 9) |
| 9 | **`eval/pick_demo.py`**: from the test backtest, the first journey (by date) of each kind: S1 connected with no email; S2 AT_RISK then RECOVERED; S3 AT_RISK then MISSED with plan B | A JSON file Member 4 uses for the demo |
| 10 | **Quality and security review**: run the whole suite (`python -m pytest`, 59 tests), review leakage, splits, input validation and IAM against [reports/test_review.md](../../reports/test_review.md); add a test for every bug found | All tests pass; findings in the review |
| 11 | **End-to-end check on the live stack**: `scripts/replay_fast.py --assert` (S1, S2, S3) and the judge's path on the hosted site after every deploy (fog demo → risk rising → alert → plan B); report anything that looks wrong | Two clean runs in a row before submission |

## Edge cases you must handle

- **Leg 2 starts at CNB** (its report is a departure delay) vs **passes through CNB** (its report is an arrival delay, departure = arrival + 2 min minimum stop).
- **Leg 1 passes CNB without reporting** (4.9% of reports are missing): case 2, using the first later report.
- **Leg 1's last report is outside the window** (> 500 km from CNB): prior quantiles.
- **Leg 1 never reports, and leg 2 has left:** MISSED (rule 3, second half).
- **Model input out of training range:** `predict_quantiles` returns None → B1.
- **Duplicate or late tick** (`as_of` ≤ `last_eval_ts`): no change; Member 1 enforces it with a conditional write, but the policy must also be idempotent.
- **Plan B equals leg 2**, or the plan B train is cancelled that day (no reports): exclude it.
- **Journey dates near the end of the test set:** trains whose runs continue past 7 Feb still have weather (fetched to 10 Feb).

## You receive / hand over

- **From Member 2:** model files and `fogmode/model.py` (contract C1). Before that, test with B1 or a stub that returns B0 (Δ = 0 with a fixed spread).
- **To Member 1:** the functions of contract C2. Tell them whenever a signature changes, and update docs/team/README.md.
- **To Member 4:** the demo scenarios (task 9) and backtest numbers for the README.
