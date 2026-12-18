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

JourneyApiFn Function URL, AWS_IAM auth: the browser signs every request (SigV4, service `lambda`, region `ap-south-1`) with temporary guest credentials from the Cognito identity pool (stack output `IdentityPoolId`). **The browser must also send `x-fogguard-owner: <key>`** on every call: a random key it creates once (32–128 of `A-Za-z0-9_-`, e.g. 24 random bytes base64url) and keeps in `localStorage`. Function URLs don't pass the Cognito identity on, so this key is what keeps one visitor's journeys apart from another's; a guest call without it gets 401. CORS allows the stack parameter `AllowedOrigin` (default `http://localhost:5173`). All times are ISO 8601 in IST.

`POST /journeys`
```json
{"email": "a@b.com", "journey_date": "2026-01-24",
 "leg1_train_no": "12301", "leg2_train_no": "12555", "destination_code": "GKP"}
```
→ `201 {"journey_id": "j-..."}`; `200` with the same id on a repeat. `400 {"error": "<field>: <reason>"}` on bad input: unknown train, not in scope, doesn't run that date, destination not after CNB, slack not 15 min – 6 h.

`GET /journeys/{id}` → `200`
```json
{
  "journey_id": "j-...", "state": "OK | AT_RISK | ENDED", "end_reason": null,
  "as_of": "2026-01-24T17:05:00+05:30", "journey_date": "2026-01-24",
  "leg1": {"train_no": "12301", "name": "...", "sched_cnb": "2026-01-24T17:40:00+05:30",
           "reported_at_cnb": false, "delay_min": {"q10": 20, "q50": 45, "q90": 80}},
  "leg2": {"train_no": "12555", "name": "...", "sched_cnb": "2026-01-24T18:40:00+05:30",
           "reported_at_cnb": false, "delay_min": {"q10": 0, "q50": 5, "q90": 25}},
  "p_miss": 0.68,
  "p_miss_history": [{"as_of": "...", "p_miss": 0.41}],
  "plan_b": {"train_no": "15003", "name": "...", "sched_cnb_dep": "...", "p_make": 0.91},
  "notifications": [{"kind": "AT_RISK", "created_at": "...", "status": "SENT"}]
}
```
- `end_reason` is one of `CONNECTED`, `MISSED` or `EXPIRED` once `state` is `ENDED`.
- `plan_b` may be `null`.
- `p_miss_history` holds at most the last 72 ticks (6 h).

`DELETE /journeys/{id}` → `204`.

Trains for the form's dropdowns come from a static file, not the API: `frontend/public/trains.json`, made by Member 4 from `routes.parquet`.
