# Team split

| Member | Area | Phases (design.md §9) | File |
|---|---|---|---|
| 1 | Model training and evaluation | 3 (EDA), 5 | [member1.md](member1.md) |
| 2 | Core logic: live features, risk, alert policy, backtest | 6, demo picks | [member2.md](member2.md) |
| 3 | Backend on AWS: SAM, DynamoDB, Lambdas, replay | 7 | [member3.md](member3.md) |
| 4 | Frontend, demo and final docs | 8 + frontend | [member4.md](member4.md) |

**Everyone can start today.** The data is ready (`data/processed/`, see [DATA_VALIDATION.md](../DATA_VALIDATION.md)). Each member builds against the contracts below, using a stub or mock where the other side isn't finished.

**Ground rules:**
- [design.md](../../design.md) is the source of truth. If you change a rule, change it there in the same pull request.
- Every number lives in `config/params.json`, never hard-coded.
- `fogmode/` is pure: no AWS calls, no system clock. `as_of` is always passed in.
- Don't commit `data/` (no licence). Don't touch the test set until the step that says so.
- Each person has a branch; merge through pull requests, and `python -m pytest` must pass.

## Getting the data on your machine

1. Unzip the Kaggle archive into `data/raw/`.
2. Download `data/raw/stations.json` from datameet (README "Data").
3. Run the four `pipeline/` scripts in order (README "Setup"). Allow ~20 min the first time; most of it is the weather download.

---

## Contracts between members

### C1. Model files: Member 1 → Members 2 and 3

Written by `train/export.py` into `model/`:

| File | Contents |
|---|---|
| `delay_q10.json`, `delay_q50.json`, `delay_q90.json` | `booster.dump_model()` of each quantile model (Δ in minutes) |
| `meta.json` | `{"model": "LGBM-V3" or "B1", "feature_version": "V3", "features": [...in order...], "categorical": {"type_code": [...], "j_zone": [...]}, "ranges": {"<feature>": [min, max]}, "quantiles": [0.1, 0.5, 0.9]}` |
| `b1.json` | B1 quantiles of Δ for every (train, i, CNB), plus the two fallback tables (design.md §6.4) |

Plus `fogmode/model.py` (Member 1 owns it):
- `load_model(model_dir) -> dict`
- `predict_quantiles(model, features: dict) -> (q10, q50, q90) | None` returns **None** when any input is outside its training range; the caller then uses B1.

### C2. Core functions: Member 2 → Member 3

All are pure functions taking plain dicts, so Member 3 only converts DynamoDB items to and from these dicts.

```text
SCHED = {"train_no", "type_code", "stops": [{"station_no", "station_code", "distance_km", "sched_min",
          "halt_min", "cum_halt_min", "in_window", "is_hub", "is_final", "cell_id", "zone", "traffic",
          "prior_q10", "prior_q50", "prior_q90"}]}
RUN   = {"train_no", "journey_date", "reports": {"<station_no>": [delay_min, event_ts]}, "last_station_no"}
CONTEXT = {"history": {...last 10 days of RUN for this train...}, "network": {...station recent sums...},
           "corridor24": {...}, "weather": {...cell -> hour rows...}, "holidays": set}

fogmode.features.build_features(run, sched, i, j, as_of, context) -> dict   # same values as build_rows.py
fogmode.risk.delay_dist_at_cnb(train_no, run, sched, as_of, model, b1, context) -> {"case", "q10", "q50", "q90"}
fogmode.risk.p_miss(leg1_dist, leg2_dist, sched1, sched2, as_of, params, seed) -> {"p_miss", "leg1_samples"}
fogmode.risk.select_plan_b(leg1_samples, candidates, params) -> {"train_no", "sched_dep_ts", "p_make"} | None
fogmode.policy.apply_policy(journey, assessment, as_of, params) -> (new_journey, email_kind | None)
```

Member 2 may refine these signatures but must update this file and tell Member 3.

### C3. HTTP API: Member 3 → Member 4

JourneyApiFn Function URL, AWS_IAM auth: the browser signs every request (SigV4, service `lambda`, region `ap-south-1`) with temporary guest credentials from the Cognito identity pool (stack output `IdentityPoolId`). **The browser must also send `x-fogguard-owner: <key>`** on every call: a random key it creates once (32–128 of `A-Za-z0-9_-`, e.g. 24 random bytes base64url) and keeps in `localStorage`. Function URLs don't pass the Cognito identity on, so this key is what keeps one visitor's journeys apart from another's; a guest call without it gets 401. CORS allows the stack parameter `AllowedOrigin`: `http://localhost:5173` while developing, the CloudFront `FrontendUrl` once hosted. All times are ISO 8601 in IST.

`POST /journeys`
```json
{"email": "a@b.com", "journey_date": "2026-01-19", "leg1_train_no": "14117", "leg2_train_no": "12368",
 "destination_code": "DDU", "transfer_profile": "STANDARD"}
```
- `201 {"journey_id": "41d4d316cf052a5c", "leg2_journey_date": "2026-01-19", "email": "pending | confirmed"}`.
  `"pending"`: tell the user to click the link in AWS's "Subscription Confirmation" email, or no alert arrives.
- `200` with the same `journey_id` and `"note": "journey already registered"` on a repeat. A **cancelled** journey can be registered again (`201`, a fresh copy).
- `400 {"error": "<reason>"}`: missing or wrong-type field, bad email, unknown `transfer_profile` (FAST / STANDARD / STEP_FREE, default STANDARD), train not in scope, the two trains the same, destination not after CNB on leg 2, leg 1 doesn't run that date, no leg-2 run leaving CNB 10 min – 6 h after leg 1 arrives, or **leg 2 has already left at the current replay time**.
- `401`: unsigned, or a guest without a valid `x-fogguard-owner`. `429`: the daily cap on new email addresses (50) is reached.

`GET /journeys/{id}` → `200` (a real response, trimmed):
```json
{
  "journey_id": "41d4d316cf052a5c", "state": "ENDED", "end_reason": "MISSED",
  "as_of": "2026-01-19T19:15:00+05:30", "journey_date": "2026-01-19",
  "destination_code": "DDU", "transfer_profile": "STANDARD",
  "leg1": {"train_no": "14117", "journey_date": "2026-01-19", "name": "KALINDI EXPRESS",
           "sched_cnb": "2026-01-19T18:15:00+05:30", "reported_at_cnb": false,
           "delay_min": {"q10": 61.6, "q50": 72.7, "q90": 93.8}},
  "leg2": {"train_no": "12368", "journey_date": "2026-01-19", "name": "VIKRAMSHILA EXP",
           "sched_cnb": "2026-01-19T18:30:00+05:30", "reported_at_cnb": true,
           "delay_min": {"q10": 45, "q50": 45, "q90": 45}},
  "p_miss": 1.0,
  "p_miss_history": [{"as_of": "2026-01-19T13:20:00+05:30", "p_miss": 0.812}],
  "plan_b": {"train_no": "12424", "name": "DBRT RAJDHANI", "sched_cnb_dep": "2026-01-19T21:07:00+05:30", "p_make": 1.0},
  "notifications": [{"kind": "AT_RISK", "created_at": "2026-01-19T12:20:00+05:30", "status": "SENT"},
                    {"kind": "MISSED", "created_at": "2026-01-19T19:15:00+05:30", "status": "SENT"}],
  "email": "pending | confirmed | unsubscribed"
}
```
- `state`: `OK`, `AT_RISK` or `ENDED`; `end_reason` (once ENDED): `CONNECTED`, `MISSED`, `EXPIRED` or `CANCELLED`.
- `leg1.sched_cnb` is the scheduled **arrival** at CNB, `leg2.sched_cnb` the scheduled **departure**. `delay_min` is the predicted delay at CNB; when `reported_at_cnb` is true the train has reported there and the three numbers are equal (the actual delay). `delay_min`, `p_miss` and `as_of` are `null` until the first evaluation.
- `p_miss_history` holds at most the last 72 ticks (6 replay hours), oldest first. `plan_b` may be `null`. `notifications.created_at` is the replay time.
- `404` for an unknown id **or another owner's journey** (the same answer, on purpose).

`DELETE /journeys/{id}` → `204` (no body). A journey that has already ended keeps its real `end_reason`.

Trains for the form's dropdowns come from a static file, not the API: `frontend/public/trains.json`, made by Member 4 with `frontend/scripts/export_trains.py` (NEXT_STEPS.md Step 2).
