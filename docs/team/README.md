# Team split

| Member | Area | Phases (design.md §9) | File |
|---|---|---|---|
| 1 (team leader) | Backend on AWS: SAM, DynamoDB, Lambdas, replay; dataset checks and validation | 1, 7 | [member1.md](member1.md) |
| 2 | Dataset building (with Member 1); delay model: training and evaluation | 1, 3 (EDA), 5 | [member2.md](member2.md) |
| 3 | Core logic: live features, risk, alert policy, backtest | 6, demo picks | [member3.md](member3.md) |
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

### C1. Model files: Member 2 → Members 1 and 3

Written by `train/export.py` into `model/`:

| File | Contents |
|---|---|
| `delay_q10.json`, `delay_q50.json`, `delay_q90.json` | `booster.dump_model()` of each quantile model (Δ in minutes) |
| `meta.json` | `{"model": "LGBM-V3" or "B1", "feature_version": "V3", "features": [...in order...], "categorical": {"type_code": [...], "j_zone": [...]}, "ranges": {"<feature>": [min, max]}, "quantiles": [0.1, 0.5, 0.9]}` |
| `b1.json` | B1 quantiles of Δ for every (train, i, CNB), plus the two fallback tables (design.md §6.4) |

Plus `fogmode/model.py` (Member 2 owns it):
- `load_model(model_dir) -> dict`
- `predict_quantiles(model, features: dict) -> (q10, q50, q90) | None` returns **None** when any input is outside its training range; the caller then uses B1.

### C2. Core functions: Member 3 → Member 1

All are pure functions taking plain dicts, so Member 1 only converts DynamoDB items to and from these dicts.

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

Member 3 may refine these signatures but must update this file and tell Member 1.

### C3. HTTP API: Member 1 → Member 4

JourneyApiFn Function URL, AWS_IAM auth: the browser signs every request (SigV4, service `lambda`, region `ap-south-1`) with temporary guest credentials from the Cognito identity pool (stack output `IdentityPoolId`). **The browser must also send `x-fogguard-owner: <key>`** on every call: a random key it creates once (32–128 of `A-Za-z0-9_-`, e.g. 24 random bytes base64url) and keeps in `localStorage`. Function URLs don't pass the Cognito identity on, so this key is what keeps one visitor's journeys apart from another's; a guest call without it gets 401. CORS allows `http://localhost:5173` (development) and the CloudFront site (`FrontendUrl`, https://d2ip5vbycp9nkk.cloudfront.net). All times are ISO 8601 in IST.

`POST /journeys`
```json
{"email": "a@b.com", "journey_date": "2026-01-19", "leg1_train_no": "14117", "leg2_train_no": "12368",
 "destination_code": "DDU", "transfer_profile": "STANDARD"}
```
- `email` is **optional**: without it nothing is emailed and every alert shows on the status page only.
- `201 {"journey_id": "41d4d316cf052a5c", "leg2_journey_date": "2026-01-19", "email": "pending | confirmed | none"}`.
  `"pending"`: tell the user to click the link in AWS's "Subscription Confirmation" email; until then alerts show on the page only.
- `200` with the same `journey_id` and `"note": "journey already registered"` on a repeat. A **cancelled** journey, or one the replay clock has gone back past (the demo loop started again), can be registered again (`201`, a fresh copy).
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
- `alternatives`: plan B first, then up to 2 more later trains from CNB to the destination that are as reliable (each `p_make` ≥ 0.8), by departure: `[{"train_no", "name", "sched_cnb_dep", "sched_dest", "p_make"}]`. `sched_dest` is the scheduled arrival at `destination_code`; `leg2.sched_dest` is the booked train's, for "2 h 45 min later". Filled when an AT_RISK or MISSED alert is made, like `plan_b`. The page links to IRCTC for fares and booking (no fares in the API: we have no fare data).
- `clock`: the replay time now (it moves on after the journey ends; `clock < as_of` means the demo loop started again).
- `notifications[]` also carries `subject` and `message` (the alert text). `status` is `PENDING`, `SENDING`, `SENT`, or `NO_EMAIL` (no address given). Only the alerts of the current registration are listed.
- `weather` (string or `null`): EvaluateFn's line on visibility along leg 1's remaining route, e.g. "Dense fog on its route: visibility 80 m near Shikohabad Jn (Kanpur Central 120 m)."
- `404` for an unknown id **or another owner's journey** (the same answer, on purpose).

`GET /journeys/{id}/explain` → `200 {"text": "...", "source": "bedrock | template", "as_of": "<as GET>"}`: 2–3 plain sentences on why the journey is in its state. The server builds the facts (the GET body as sentences, `functions/journey_api/app.py::facts`); Amazon Nova Lite (Bedrock, `MODEL_ID`) only rewords them, and a reply with any number not in the facts is dropped. On any Bedrock failure `source` is `template` and `text` is the facts themselves. Bedrock replies are cached on the journey per `as_of`, so polling costs one call per replay tick at most. Same owner rules and `404` as GET.

`POST /journeys/{id}/restart` → the same as `POST /journeys` with the journey's own fields and email: `201` once the demo loop has gone back past it, else `200` "journey already registered". Same owner rules and `404`.

`GET /clock` → `200 {"as_of": "2026-01-22T08:30:00+05:30", "loop": ["2026-01-22T07:45:00+05:30", "2026-01-22T10:45:00+05:30"] | null}`. `loop` is set only while the scheduler is running the demo loop (a tick in the last 150 s); the page shows the "Try the fog demo" button only then.

`DELETE /journeys/{id}` → `204` (no body). A journey that has already ended keeps its real `end_reason`.

Trains for the form's dropdowns come from a static file, not the API: `frontend/public/trains.json`, made by Member 4 with `frontend/scripts/export_trains.py` (NEXT_STEPS.md Step 2).
