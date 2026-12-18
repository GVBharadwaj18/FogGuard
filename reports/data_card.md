# Data card

Written by `pipeline/check_raw.py` from `data/raw/`. Sources, licences and rules: design.md §2.

**Checks: 16 of 16 passed.**

| Check | Result | Detail |
|---|---|---|
| All 5 raw files present in data/raw/ | PASS |  |
| Columns of combined_delay.csv | PASS |  |
| Columns of combined_schedule.csv | PASS |  |
| Columns of train_details.csv | PASS |  |
| Columns of station_full_names.csv | PASS |  |
| Every schedule train is in train_details (after padding) | PASS |  |
| Schedule has no duplicate (train_no, station_no) | PASS |  |
| Schedule times are all HH:MM with hour <= 23 | PASS |  |
| Hub CNB exists in the schedule | PASS | 436 trains stop there |
| Delay file train_no is always 5 digits | PASS | {5: 38428703} |
| Delay dates cover 2025-02-08 .. 2026-02-07 | PASS | 2025-02-08 .. 2026-02-07 |
| No duplicate (date, train_no, station_no) | PASS | 0 duplicates |
| `date` is the journey start date | PASS | 100.00% of non-daily multi-day runs include station 1 |
| Every station_renames old_code has coordinates | PASS |  |
| Every in-scope station has coordinates (after renames) | PASS |  |
| holidays.csv has 17 gazetted holidays for 2025 and for 2026 | PASS | {2025: 17, 2026: 17} |

## Facts

| Fact | Value |
|---|---|
| train_details rows | 8992 |
| train_details train_no shorter than 5 digits (padded) | 607 |
| Duplicate train_no in train_details (excluded) | 272 |
| type_code counts | {'PASS-TRAINS': np.int64(4538), 'EXP-TRAINS': np.int64(2255), 'SF-TRAINS': np.int64(1382), 'PRM-TRAINS': np.int64(448), 'T18-TRAINS': np.int64(198), 'SHT-TRAINS': np.int64(64), 'GRB-TRAINS': np.int64(54), 'RAJ-TRAINS': np.int64(53)} |
| Schedule rows / trains | 172,112 / 8,673 |
| station_full_names rows | 8963 |
| Delay rows | 38,428,703 |
| Empty delay | 1,874,271 (4.88%) |
| Delay outside [-120, 1440] (set to empty in Phase 2) | 15,073 |
| Early arrivals (negative delay, kept) | 773,174 |
| Delay rows whose station_name differs from the schedule at the same station_no | 0 of 0 (0.00%) |
| Non-daily multi-day trains used for the date check | 1,743 trains, 102,566 runs |
| Scope trains (preview; Phase 2 recomputes) | 92 |
| Scope stations / train-stops in the window | 247 / 1,364 |
| stations.json stations / with coordinates | 8,990 / 8,697 |

## Phase 2: prepare.py

| Step | Count |
|---|---|
| candidate trains (first digit, unique in train_details, stop at hub) | 322 |
| delay rows using a pre-rename station code (mapped to the new code) | 2,503 |
| trains dropped: duplicate stops or schedule going backwards | 0 |
| delay rows aligned exactly | 913,949 |
| delay rows aligned by station name | 452,965 |
| delay rows dropped (no unique match) | 47,931 |
| delays outside [-120, 1440] set to empty | 405 |
| duplicate (date, train, stop) rows dropped | 0 |
| scope trains (>= 200 journey dates with a valid window delay before 2026) | 92 |
| runs dropped: under 50% of window stops reported (incl. not run) | 579 |
| runs kept | 32,584 |
| placeholder zeros set to empty (late -> 0 -> late) | 1,056 |
| unconfirmed last-stop spikes set to empty (> 300 min above the previous report) | 84 |
| runs with exactly 1 out-of-order stop (that stop set to empty) | 189 |
| runs dropped: more than 1 out-of-order stop | 15 |
| stations by coordinate source | {'own': 232, 'renamed': 15} |
| weather cells | 154 |
| stops rows (run x window stop) | 484,745 |
| stops with a valid delay | 472,441 |
| valid stops missing weather | 0 |
| runs per split | {'train': 29237, 'test': 1757, 'val': 1575} |
| valid stops in fog (visibility < 1 km) per split | {'train': 4486, 'val': 2718, 'test': 1096} |

## Phase 4: build_rows.py

Rows: **4,055,675**.

| Split | Rows | Runs |
|---|---|---|
| train | 3,633,261 | 29,237 |
| val | 202,221 | 1,575 |
| test | 220,193 | 1,757 |

Missing share per input (%): `delay_trend` 11.5, `recent_delay_j` 1.9

