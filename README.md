# Fog Mode / FogGuard AI

Proactive connection-risk alerts for two-train journeys on Indian Railways' North India fog belt: warn the passenger when the connection is at risk under patchy train updates, and name the next service they can take.

## Docs

| Doc | What's in it |
|---|---|
| [docs/FINAL_PLAN.md](docs/FINAL_PLAN.md) | The plan we follow, start to end, including the changes from the original plan |
| [docs/PROGRESS.md](docs/PROGRESS.md) | What's built, what's verified, what the data says |
| [docs/NEXT_STEPS.md](docs/NEXT_STEPS.md) | Ordered to-do list by phase and owner |
| [docs/architecture.md](docs/architecture.md) | Flow diagram and team ownership |

## Changes from the original plan

The original plan assumed a GTFS commuter network. The real corridor data changed these points (details and evidence in [FINAL_PLAN.md](docs/FINAL_PLAN.md#changes-from-the-original-plan)):

* **Data and feed:** Indian Railways actuals + Open-Meteo instead of GTFS. There's no public live feed, so **replay is the primary mode**.
* **Delay baseline fitted from data:** delays here run tens of minutes to hours (median 23 min, q95 251 min), about 10× wider than the original defaults. The prior and the "how early can a train arrive" floor are refitted too.
* **Expiry** counts from leg 1's estimated arrival as well, since 8.5% of stops are more than 3 h late. **Plan-B window** widened to −4 h / +6 h.
* **Policy fixes:** MISSED has its own confirmation count; the "leg 2 treated as departed" rule is now reachable; `advance_journey` saves each decision.
* **Data splits:** replay files for val and test days; journeys where leg 1 continues to the destination removed.
* **Scale:** candidate samples must be reused across journeys to fit 1,000 journeys in EvaluateFn's 60 s.
* **Additions:** Bedrock phrases email only (SMS stays template); weather is a validated V2 feature experiment, not part of V1.

## Data (`data/processed/`, gitignored, rebuildable)

Built by [scripts/build_indian_rail_dataset.py](scripts/build_indian_rail_dataset.py) for 16 stations (NDLS, DLI, ANVT, GZB, ALJN, TDL, ETW, CNB, LKO, PRYJ, DDU, PNBE, AGC, MTJ, VGLJ, MB), 2025-11-01 → 2026-02-10, from `pjay-in/indian-railways-delays`, `KoyenaChowdhury/RSTGCN` and Open-Meteo. Main outputs: 65,229 train-stop rows with weather, 45,243 connecting journeys (66.6% made), and patchy replay feeds for the train, val and test splits. Platforms and transfer times are synthetic; delays are real.

## Layout

* `fogmode/`: pure decision core (`state`, `features`, `distributions`, `risk`, `policy`, `model`, `adapters`, `store`, `weather`, `bedrock_explainer`)
* `functions/`: Lambda handlers (`journey_api`, `ingest`, `evaluate`, `notify`), still skeletons
* `config/corridor.json`, `model/params.json`: stations and transfer p90s; every threshold
* `scripts/`, `dataset/`, `train/`, `eval/`, `sim/`: data build, snapshots, baseline fit and training, backtest, replay
* `schemas/`, `template.yaml`, `tests/`, `frontend/`

## Commands

```bash
python -m unittest discover -s tests -v     # 13 tests, incl. the plan's §1.2 table
python scripts/build_indian_rail_dataset.py # rebuild data/processed (uses data/raw cache)
python train/fit_baseline.py                # refit the delay baseline into model/params.json
python -m sim.replay --limit 5              # replay the Dec 2025 fog wave through IngestFn
```
