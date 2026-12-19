# Backtest report

Written by `eval/backtest.py`: real CNB connections replayed every 5 minutes through `fogmode.risk` and `fogmode.policy` (design.md §7.6). Arrival and departure times are real; each passenger's profile and transfer time are synthetic (an assumption, design.md §10 item 6).

**theta_alert = 0.6.** No setting met false alarms ≤ 15% on validation (0.6 gave 15.1%), so the strictest setting in the grid was used (the rule's fallback).

## Validation (1–18 Jan 2026)

| theta_alert | journeys | missed share | missed alerted >= 30 min before A | false alarms (made but alerted) | emails per journey | plan B offered (share of alert emails) | plan B actually catchable | calibration error (10 bins, 60 min before) |
|---|---|---|---|---|---|---|---|---|
| 0.4 | 2,000 | 0.246 | 0.978 | 0.330 | 1.065 | 0.710 | 0.943 | 0.023 |
| 0.5 | 2,000 | 0.246 | 0.947 | 0.231 | 0.852 | 0.685 | 0.942 | 0.023 |
| 0.6 | 2,000 | 0.246 | 0.904 | 0.151 | 0.681 | 0.667 | 0.943 | 0.023 |

## Test (19 Jan – 7 Feb 2026), run once

| theta_alert | journeys | missed share | missed alerted >= 30 min before A | false alarms (made but alerted) | emails per journey | plan B offered (share of alert emails) | plan B actually catchable | calibration error (10 bins, 60 min before) |
|---|---|---|---|---|---|---|---|---|
| 0.6 | 2,000 | 0.201 | 0.856 | 0.080 | 0.471 | 0.727 | 0.936 | 0.017 |
