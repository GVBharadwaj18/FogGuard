# Fog Mode / FogGuard AI — Architecture Review

## 1. End-to-End Flow

```mermaid
flowchart LR
    Sched["EventBridge Scheduler (1 min)"] -->|LIVE| Ingest["IngestFn (Lambda)"]
    Replay["sim/replay.py"] -->|REPLAY| Ingest
    Feed["Rail Feed + Open-Meteo"] --> Ingest
    Ingest --> DDB[("DynamoDB: fogmode")]
    Ingest -->|TelemetryIngested| Bus["EventBridge: fogmode-bus"]
    Bus --> Eval["EvaluateFn (Lambda)"]
    Eval -->|"TransactWrite: JOURNEY + NOTIFY#"| DDB
    DDB -->|Stream INSERT NOTIFY#| Pipe["fogmode-outbox-pipe"]
    Pipe -->|ConnectionAlertDecided| Bus
    Bus --> Notify["NotifyFn (Lambda)"]
    Notify -->|"Explain (Bedrock/Template)"| SNS["SNS: fogmode-alerts"]
    API["JourneyApiFn (Function URL)"] --> DDB
    UI["React Dashboard (frontend/)"] --> API
```

## 2. How the Two Specs Fit Together

| Requirement | FogGuard AI Feature | Fog Mode Architecture Implementation |
|---|---|---|
| Weather & Fog Risk | Open-Meteo visibility, humidity, dew point | `fogmode/weather.py` + 16-station hourly dataset |
| Delay Prediction | Fitted baseline + LightGBM quantile model (weather as a V2 experiment) | `train/fit_baseline.py`, `train/train_delay_model.py` + pure-Python `fogmode/model.py` |
| Connection Risk Engine | `p_miss` with platform transfer time | `fogmode/risk.py` (N=2,000 seeded Monte Carlo) |
| Patchy Updates & Alerting | Avoid false alarms & flip-flops | `fogmode/state.py` + `fogmode/policy.py` (debounce, hysteresis, cooldown) |
| Alternative Services | Next train from same interchange | `fogmode/risk.py:select_backup` |
| AI Explanations | Amazon Bedrock passenger summary | `fogmode/bedrock_explainer.py` (with offline fallback) |
| AWS Serverless Backbone | EventBridge, Lambda, DynamoDB, SNS | `template.yaml` + transactional outbox pipe |

## 3. Team Module Ownership

| Member | Primary Modules |
|---|---|
| Member 1 | `frontend/`, dashboard UI & journey status polling |
| Member 2 | `scripts/build_indian_rail_dataset.py`, `fogmode/weather.py`, `dataset/`, `train/`, `eval/` |
| Member 3 | `template.yaml`, `functions/`, `fogmode/store.py`, `fogmode/bedrock_explainer.py` |
| Member 4 | `fogmode/state.py`, `fogmode/distributions.py`, `fogmode/risk.py`, `fogmode/policy.py`, `tests/` |
