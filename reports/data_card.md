# Data card

## Raw checks (pipeline/check_raw.py)

Source: Kaggle 'Indian Railways - Delay Dataset' (RXYDENXD), scraped from etrain.info. No licence stated: academic use only, never committed.

| Check | Result |
|---|---|
| columns combined_delay.csv | ['date', 'station_no', 'station_name', 'delay', 'train_no'] |
| columns combined_schedule.csv | ['station_no', 'station_name', 'distance_from_origin', 'arrival_day', 'arrival_time', 'departure_day', 'departure_time', 'train_no'] |
| columns train_details.csv | ['train_no', 'train_name', 'type_code'] |
| columns station_full_names.csv | ['station_name', 'station_full_name', 'station_zone', 'station_address'] |
| delay rows | 38428703 |
| date range | 2025-02-08 .. 2026-02-07 |
| empty delay | 1874271 (4.88%) |
| delay outside [-120, 1440] | 15073 (0.04%); max 525592 |
| early arrivals (delay < 0) | 773174 |
| station_no range | 1 .. 121 |
| train_no lengths in combined_delay | [5] |
| days with no data | 0 |
| duplicate (date, train, station_no) | 0 |
| multi-day (train, date) groups that include station_no 1 | 100.00% of 491256 |
| schedule rows / trains | 172112 / 8673 |
| schedule duplicate stops | 0 |
| schedule bad time formats | 0 |
| train_details train_no lengths | {5: 8385, 4: 605, 3: 2} |
| train_details duplicate train_no | 272 numbers (544 rows) |
| schedule trains missing from train_details after padding | 0 |
| type_code counts | {'PASS-TRAINS': 4538, 'EXP-TRAINS': 2255, 'SF-TRAINS': 1382, 'PRM-TRAINS': 448, 'T18-TRAINS': 198, 'SHT-TRAINS': 64, 'GRB-TRAINS': 54, 'RAJ-TRAINS': 53} |
| station names rows | 8963 |
| trains stopping at CNB | 436 |
| renames: new codes in schedule | all present |

## Preparation (pipeline/prepare.py)

| Step | Result |
|---|---|
| schedule trains excluded (duplicate stop, missing or decreasing times) | 0 |
| candidate trains (first digit, unique in train_details, stop at hub, clean schedule) | 322 |
| delay rows for candidate trains | 1414845 |
| delay rows with a pre-rename station code, mapped | 2503 |
| alignment: exact / fixed by name / dropped | 64.60% / 32.02% / 3.39% |
| duplicate (date, train, station_no) after alignment, dropped | 0 |
| delays outside the valid range, set empty | 405 |
| runs with event times out of order: none / 1 stop emptied / excluded | 96.71% / 2.85% / 0.44% |
| last reported delays > 300 min above the previous stop, set empty | 148 |
| scope trains (also >= 200 training dates) | 92 |
| runs: total / kept (>= 50% of window stops valid) | 33054 / 32478 |
| station coordinates: own / rename / nearest on route / none | 476 / 15 / 7 / 0 |
| network: trains / valid rows read / reports kept at window stations | 2479 / 10481897 / 2759271 |
| stations in window | 247 |
| train-stops in window | 1364 |
| train: runs / stop rows / hub delays / median hub delay (min) | 29148 / 697206 / 28981 / 16 |
| val: runs / stop rows / hub delays / median hub delay (min) | 1573 / 37556 / 1573 / 33 |
| test: runs / stop rows / hub delays / median hub delay (min) | 1757 / 41817 / 1757 / 17 |
| stops with valid delay | 97.08% |
| recent_delay filled (in window) | 96.18% |

## Training rows (pipeline/build_rows.py)

| Item | Value |
|---|---|
| rows | 1055393 |
| targets dropped (same event time as i) | 39 |
| rows missing weather | 0 |
| train: rows / hub-target rows / runs | 945805 / 195387 / 29148 |
| val: rows / hub-target rows / runs | 51662 / 10760 / 1573 |
| test: rows / hub-target rows / runs | 57926 / 12037 / 1757 |
| missing share per feature (train), where > 0 | {'delay_trend': 0.0544, 'recent_delay_j': 0.0201, 'recent_delta_ij': 0.021, 'recent_delay_i': 0.0199, 'last3_delta_ij': 0.0085, 'last3_delay_j': 0.0085, 'origin_delay': 0.023, 'delay_trend_3': 0.1513, 'j_others_delay_2h': 0.1049, 'j_others_change_2h': 0.1142, 'path_others_change_2h': 0.0284} |
| label_delta quantiles q10/q50/q90 (train) | [-28.0, 2.0, 50.0] |
