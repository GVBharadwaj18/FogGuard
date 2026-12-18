# FogGuard

Train delay prediction and connection-risk alerts for Indian Railways, built for the North Indian fog season.

1. **Delay predictor (ML).** Given a train's latest reported delay at one station, it predicts the arrival delay at a later station, with a likely range (10th–90th percentile). It learns from one year of real recorded data (Feb 2025 – Feb 2026).
2. **Fog Mode app (AWS).** A passenger registers a two-train journey that changes at **Kanpur Central (CNB)**. The app emails an alert when the connection is at risk, plus the next train that can still be caught. It runs on Amazon EventBridge, AWS Lambda, Amazon DynamoDB and Amazon SNS, replaying real recorded data from 19 Jan – 7 Feb 2026, a period the model never trains on.

**The full implementation plan is [design.md](design.md).** Every decision, dataset, input, threshold and phase is there, along with the data checks already run.

> This repo replaced an earlier version on 18 Dec 2026 (different datasets, 16 stations, GTFS-style design). That version is still in the git history at commit `0f67bc5`.

## Status

| Phase | What | Status |
|---|---|---|
| 1 | Setup, download, data checks | Mostly done: data downloaded and checked, config files written. `pipeline/check_raw.py` still to write |
| 2 | Data preparation | Not started |
| 3 | Exploratory analysis | Not started |
| 4 | Training rows and features | Not started |
| 5 | Models and evaluation | Not started |
| 6 | Risk, alert policy, backtest | Not started |
| 7 | AWS app | Not started |
| 8 | Demo, tests, documentation | Not started |

Every file in the repo exists as a stub. Each stub's first line names its phase and the design.md section it implements; unfinished functions raise `NotImplementedError("Phase N")`.

## Data (not in this repo)

The data is about 1 GB, and the delay dataset has no stated licence, so `data/` is git-ignored. Each person downloads it into `data/raw/`:

| File | Source |
|---|---|
| `combined_delay.csv`, `combined_schedule.csv`, `train_details.csv`, `station_full_names.csv` | Kaggle, [Indian Railways - Delay Dataset](https://www.kaggle.com/datasets/rxydenxd/indian-railways-delay-dataset) (Download button, unzip) |
| `stations.json` | [datameet/railways stations.json](https://raw.githubusercontent.com/datameet/railways/master/stations.json) |
| Weather | Fetched by `pipeline/fetch_weather.py` from the [Open-Meteo historical archive](https://open-meteo.com/en/docs/historical-weather-api). Nothing to download |

These are in the repo, under `config/`:
- `holidays.csv`: the 2025 and 2026 government gazetted holidays (DoPT Annexure-I).
- `station_renames.csv`: stations renamed since 2016, mapped to their old codes.
- `params.json`: every number the system uses.

## Setup

```bash
python --version            # 3.13
pip install -r requirements.txt
python pipeline/check_raw.py   # Phase 1: re-checks data/raw and writes reports/data_card.md
pytest                       # stubs are skipped until their phase
```

The AWS SAM CLI is needed only from Phase 7.

## Layout

```
config/     params.json  holidays.csv  station_renames.csv
fogmode/    pure core: features, quantiles, risk, policy, model (tree walker), store
pipeline/   check_raw, prepare, fetch_weather, build_rows
train/      baselines, train_models, export
eval/       evaluate, backtest, pick_demo
functions/  Lambda handlers: journey_api, ingest, evaluate, notify
scripts/    load_tables, build_replay, replay_fast, fogmode_cli
model/      exported model files (Phase 5)
reports/    data_card, eda, model_report, backtest_report
tests/
template.yaml   AWS SAM (Phase 7)
```

## Data credits

- Delay data: RXYDENXD on Kaggle, scraped from etrain.info.
- Weather: Open-Meteo (CC BY 4.0).
- Station coordinates: datameet/railways.
- Holidays: Department of Personnel and Training, Government of India.
