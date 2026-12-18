# Backtest report

Written by `eval/backtest.py`: real CNB connections replayed every 5 minutes through `fogmode.risk` and `fogmode.policy` (design.md §7.6). Arrival and departure times are real; each passenger's profile and transfer time are synthetic (an assumption, design.md §10 item 6).

**theta_alert = 0.6.** No setting met false alarms ≤ 15% on validation (0.6 gave 15.2%), so the strictest setting in the grid was used (the rule's fallback).

## Validation (1–18 Jan 2026)

| theta_alert | journeys | missed share | missed alerted >= 30 min before A | false alarms (made but alerted) | emails per journey | plan B offered (share of alert emails) | plan B actually catchable | calibration error (10 bins, 60 min before) |
|---|---|---|---|---|---|---|---|---|
| 0.4 | 2,000 | 0.246 | 0.976 | 0.329 | 1.064 | 0.711 | 0.940 | 0.022 |
| 0.5 | 2,000 | 0.246 | 0.947 | 0.231 | 0.853 | 0.688 | 0.939 | 0.022 |
| 0.6 | 2,000 | 0.246 | 0.902 | 0.152 | 0.683 | 0.671 | 0.940 | 0.022 |

## Test (19 Jan – 7 Feb 2026), run once

| theta_alert | journeys | missed share | missed alerted >= 30 min before A | false alarms (made but alerted) | emails per journey | plan B offered (share of alert emails) | plan B actually catchable | calibration error (10 bins, 60 min before) |
|---|---|---|---|---|---|---|---|---|
| 0.6 | 2,000 | 0.201 | 0.856 | 0.082 | 0.474 | 0.726 | 0.936 | 0.017 |
