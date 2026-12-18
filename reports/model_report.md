# Model report

Written by `train/train_models.py`. Errors are in minutes of delay change (design.md §6).

## Decision (gates fixed in advance, applied on validation)

- **Weather kept:** True. MAE on fog rows: V1 38.2 → V2 37.0 min (+3.1%); overall: V1 37.3 → V2 36.8 min.
- **Shipped model: LGBM-V2.** Its validation MAE 36.8 vs best baseline 41.9 (needs to be ≥ 10% lower for LightGBM).

## Validation (1–18 Jan 2026)

| Model | rows | MAE | RMSE | R2 (delta) | category accuracy | category macro-F1 | MAE (CNB targets) | q10-q90 coverage |
|---|---|---|---|---|---|---|---|---|
| B0 persistence | 202,221 | 46.6 | 79.8 | -0.236 | 0.551 | 0.564 | 43.5 | — |
| B1 historical quantiles | 202,221 | 41.9 | 75.5 | -0.107 | 0.627 | 0.635 | 38.2 | 0.636 |
| Ridge | 202,221 | 47.4 | 66.2 | 0.150 | 0.538 | 0.511 | 43.0 | — |
| LGBM-V1 | 202,221 | 37.3 | 62.4 | 0.243 | 0.626 | 0.622 | 34.8 | 0.788 |
| LGBM-V2 | 202,221 | 36.8 | 60.6 | 0.287 | 0.625 | 0.618 | 34.7 | 0.784 |

## Test (19 Jan – 7 Feb 2026), evaluated once

| Model | rows | MAE | RMSE | R2 (delta) | category accuracy | category macro-F1 | MAE (CNB targets) | q10-q90 coverage |
|---|---|---|---|---|---|---|---|---|
| B0 persistence | 220,193 | 36.2 | 67.6 | -0.118 | 0.554 | 0.575 | 35.6 | — |
| B1 historical quantiles | 220,193 | 31.5 | 63.8 | 0.005 | 0.649 | 0.652 | 31.2 | 0.719 |
| Ridge | 220,193 | 35.9 | 59.9 | 0.122 | 0.542 | 0.565 | 34.7 | — |
| LGBM-V1 | 220,193 | 31.1 | 60.6 | 0.101 | 0.614 | 0.630 | 30.5 | 0.764 |
| LGBM-V2 | 220,193 | 30.9 | 59.4 | 0.135 | 0.609 | 0.627 | 30.2 | 0.767 |

## Test breakdowns for the shipped model (LGBM-V2), MAE

**stops ahead**

| Group | Rows | MAE |
|---|---|---|
| 1 | 43,946 | 17.9 |
| 2-3 | 62,714 | 27.6 |
| 4-8 | 68,652 | 34.0 |
| 9+ | 44,881 | 43.4 |

**train type**

| Group | Rows | MAE |
|---|---|---|
| EXP-TRAINS | 114,910 | 28.8 |
| PRM-TRAINS | 3,812 | 25.2 |
| RAJ-TRAINS | 6,346 | 34.0 |
| SF-TRAINS | 91,035 | 34.0 |
| SHT-TRAINS | 4,090 | 21.7 |

**fog at i (visibility < 1 km)**

| Group | Rows | MAE |
|---|---|---|
| clear | 209,287 | 29.3 |
| fog | 10,906 | 61.3 |

**fog ahead (min visibility < 1 km)**

| Group | Rows | MAE |
|---|---|---|
| clear | 201,924 | 27.6 |
| fog | 18,269 | 67.5 |

**minutes since report**

| Group | Rows | MAE |
|---|---|---|
| 0 | 57,765 | 25.9 |
| 1-30 | 86,901 | 27.6 |
| 31-60 | 37,919 | 32.9 |
| 60+ | 37,608 | 44.1 |

**week**

| Group | Rows | MAE |
|---|---|---|
| 2026-W04 | 74,985 | 18.1 |
| 2026-W05 | 78,500 | 41.6 |
| 2026-W06 | 66,708 | 32.6 |

**target station (10 busiest)**

| Group | Rows | MAE |
|---|---|---|
| ALJN | 7,148 | 43.8 |
| CNB | 46,367 | 30.2 |
| DDU | 5,640 | 31.4 |
| ETW | 3,644 | 33.5 |
| FTP | 3,353 | 30.6 |
| GZB | 6,690 | 44.0 |
| NDLS | 8,585 | 54.5 |
| ON | 4,532 | 24.1 |
| PRYJ | 3,458 | 28.3 |
| TDL | 4,693 | 34.4 |

## Silence check (LightGBM can't enforce it during quantile training, so it is checked here)

Median predicted change on test by how overdue the train's next report is. It should not go down as silence grows.

| Overdue (min) | Rows | Median predicted change |
|---|---|---|
| 0 | 198,443 | +5.5 |
| 1-15 | 14,170 | +17.8 |
| 16-30 | 3,926 | +35.8 |
| 31-60 | 2,714 | +58.9 |
| 60+ | 940 | +80.0 |

## Input importance (gain share, LGBM-V2 median model)

| Input | Share % |
|---|---|
| `recent_delay_j` | 39.8 |
| `delay_i` | 17.0 |
| `sched_min_per_km` | 8.9 |
| `overdue_min` | 8.4 |
| `sched_run_min` | 4.1 |
| `stops_ahead` | 4.0 |
| `j_is_final` | 3.5 |
| `dist_ahead_km` | 3.5 |
| `network_delay_60m` | 3.0 |
| `sched_load_j` | 1.8 |
| `delay_trend` | 1.5 |
| `is_origin_obs` | 1.4 |
| `hour_ist` | 1.1 |
| `type_code` | 1.0 |
| `mins_since_report` | 0.5 |
| `min_vis_ahead` | 0.3 |
| `temp_i` | 0.3 |
| `rh_i` | 0.0 |
| `vis_i` | 0.0 |
| `holiday_window` | 0.0 |
| `day_of_week` | 0.0 |
| `fog_hours_12h_i` | 0.0 |
| `wind_i` | 0.0 |
| `precip_3h_i` | 0.0 |
