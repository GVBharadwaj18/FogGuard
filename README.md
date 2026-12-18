# FogGuard

Train delay prediction and connection-risk alerts for Indian Railways, built for the North Indian fog season.

1. **Delay predictor (ML).** Given a train's latest reported delay at one station, it predicts the arrival delay at a later station, with a likely range (10th–90th percentile). It learns from one year of real recorded data (Feb 2025 – Feb 2026).
2. **Fog Mode app (AWS).** A passenger registers a two-train journey that changes at **Kanpur Central (CNB)**. The app emails an alert when the connection is at risk, plus the next train that can still be caught. It runs on Amazon EventBridge, AWS Lambda, Amazon DynamoDB and Amazon SNS, replaying real recorded data from 19 Jan – 7 Feb 2026, a period the model never trains on.

**The full implementation plan is [design.md](design.md).** Every decision, dataset, input, threshold and phase is there, along with the data checks already run. Data checks are in [docs/DATA_VALIDATION.md](docs/DATA_VALIDATION.md), and who builds what is in [docs/team/](docs/team/README.md) (member1–4 and the contracts between them).

> This repo replaced an earlier version on 18 Dec 2026 (different datasets, 16 stations, GTFS-style design). That version is still in the git history at commit `0f67bc5`.

## Status

| Phase | What | Status |
|---|---|---|
| 1 | Setup, download, data checks | Done: `pipeline/check_raw.py` passes every check |
| 2 | Data preparation | Done: `prepare.py`, `fetch_weather.py`; `tests/test_data.py` passes |
| 3 | Exploratory analysis | Not started |
| 4 | Training rows and features | Done: `build_rows.py`, 1.05M rows with 41 candidate inputs (design.md §5.3); `tests/test_leakage.py` passes. Preview: the recommended inputs beat the plain design inputs by 13% (§6.5) |
| 5 | Models and evaluation | Not started |
| 6 | Risk, alert policy, backtest | Not started |
| 7 | AWS app | Not started |
| 8 | Demo, tests, documentation | Not started |

Phases 1, 2 and 4 are implemented; everything else is a stub. Each stub's first line names its phase and the design.md section it implements; unfinished functions raise `NotImplementedError("Phase N")`.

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
python --version                 # 3.13 planned; the pipeline also runs on 3.10+
pip install -r requirements.txt
python pipeline/check_raw.py     # Phase 1: checks data/raw, converts the delay CSV to parquet (~20 s)
python pipeline/prepare.py       # Phase 2: stops.parquet, stations.parquet (~2 min)
python pipeline/fetch_weather.py # Phase 2: Open-Meteo, cached per cell (~15 min the first time)
python pipeline/build_rows.py    # Phase 4: rows_{train,val,test}.parquet (~40 s)
python -m pytest                 # data and leakage tests; later-phase stubs are skipped
```

Every count and everything dropped is written to `reports/data_card.md`.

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
