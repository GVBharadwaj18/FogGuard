# Exploratory analysis (training dates only: 2025-02-08 … 2025-12-31)

Written by `eval/eda.py`. Test dates are never looked at here. Medians are used because delays are heavily skewed.

## 1. How is delay spread at CNB, by month and by train type?

Median 16 min, 90th percentile 115 min over 29,011 arrivals. Worst month 2025-02 (45 min), best 2025-09 (10 min). By type: SHT-TRAINS 1 min … PRM-TRAINS 29 min.

![](figures/q1_cnb_month.png)
![](figures/q1_cnb_type.png)

## 2. How does the delay change grow with stops ahead?

Median change: 1 stops +2 min, 2-3 stops +3 min, 4-8 stops +5 min, 9-15 stops +8 min, 16+ stops +15 min. Further targets gain more delay, so `stops_ahead` and distance matter.

![](figures/q2_delta_horizon.png)

## 3. Do trains recover time near their final stop?

Median delay change when the target is the train's last stop: -9 min, versus +5 min otherwise. Timetables pad the last section, so `j_is_final` is a real input.

## 4. In fog hours, are delays and delay growth higher than in clear hours?

Yes. Median delay in fog 100 min vs clear 21 min (4,486 fog reports). Median delay *change* when there is fog ahead on the route (visibility < 1 km): +42 min vs +3 min without. Fog both explains current lateness and predicts extra delay ahead.

![](figures/q4_fog.png)

## 5. Do missing reports cluster by station?

Overall 2.7% of train passes are unreported, but it is uneven: the worst station is BNRS (90%), while 186 of 247 stations are under 1%. Silence is partly about the station, which the patchy-update inputs must cope with.

![](figures/q5_missing.png)

## 6. How much does delay vary by hour of day?

From 15 min (hour 12) to 28 min (hour 0). Night and early-morning trains, when fog forms, run later.

![](figures/q6_hour.png)
