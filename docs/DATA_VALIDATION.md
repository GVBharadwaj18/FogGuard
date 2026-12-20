# Data validation: test cases and edge cases

What the FogGuard dataset is checked against, the result of each check on the full download (18 Dec 2026), and how each edge case is handled.

The rules come from [design.md](../design.md) §2–§5. The counts come from `reports/data_card.md`, which the pipeline rewrites on every run.

**Re-run everything:**

```bash
python pipeline/check_raw.py      # raw-file checks          (§1)
python pipeline/prepare.py        # cleaning + edge cases    (§2, §3)
python pipeline/fetch_weather.py  # weather                  (§4)
python pipeline/build_rows.py     # training rows            (§5)
python -m pytest                  # automated tests          (§6)
```

Status: **every check passes.** 14 automated tests pass; 4 test files for later phases are skipped until those phases exist.

---

## 1. Raw-file checks (`pipeline/check_raw.py`)

Each is a hard check: if it fails, the script exits with an error and marks it **FAIL** in the data card.

| # | Check | Expected | Result |
|---|---|---|---|
| R1 | Column names of all 4 CSVs | Exactly as in design.md §2 | ✅ match |
| R2 | `train_no` in `combined_delay` is 5-digit text | Only length 5 | ✅ (leading zeros kept, e.g. `00961`) |
| R3 | Calendar coverage | No missing day, 2025-02-08 … 2026-02-07 | ✅ 0 missing days |
| R4 | `date` is the journey **start** date, not the date at each station | Every (train, date) group of a multi-day train includes `station_no` 1 | ✅ 100% of 491,256 groups |
| R5 | Schedule: duplicate stops | 0 | ✅ 0 |
| R6 | Schedule: time format `HH:MM`, hours 00–23 | 0 bad | ✅ 0 |
| R7 | Every schedule train is in `train_details` after padding its number to 5 digits | 0 missing | ✅ 0 |
| R8 | Hub station CNB exists | > 0 trains | ✅ 436 trains |
| R9 | Every new code in `config/station_renames.csv` is in the schedule | all present | ✅ |

Measured and recorded, not pass/fail:

| Fact | Value |
|---|---|
| Delay rows | 38,428,703 |
| Empty delays | 1,874,271 (4.88%) |
| Delays outside [−120, 1440] min | 15,073 (0.04%); max 525,592 |
| Early arrivals (delay < 0) | 773,174 |
| Duplicate (date, train, station_no) | 0 |
| `train_details` number lengths | 5 digits 8,385 · 4 digits 605 · 3 digits 2 |
| Duplicate train numbers in `train_details` | 272 numbers (544 rows) |

---

## 2. Edge cases in the delay and timetable data (`pipeline/prepare.py`)

| # | Edge case | Example / size | How it's handled | Checked by |
|---|---|---|---|---|
| E1 | Train numbers lose leading zeros if read as numbers | `00961` → `961` | Every file is read as text; `train_details.train_no` is zero-padded to 5 digits | R2, R7 |
| E2 | Same train number twice in `train_details` | 272 numbers | Those trains are excluded (type unknown) | data card |
| E3 | Delay row's `station_no` points at a different station than the schedule | 32% of candidate rows | If the station name appears exactly once in the train's schedule, the row moves to that stop; otherwise it is dropped. Exact 64.60% / fixed 32.02% / dropped 3.39% | data card |
| E4 | Renamed stations: the schedule uses the new code, delay rows use the **old** one | `JAIS`→`GUGD`, `KCJ`→`JAIC`, `FTG`→`THWM`; 2,503 rows | Old → new mapping before alignment, only for old codes the schedule never uses itself. Without it, 3 of 247 window stations had no data | data card (247 stations) |
| E5 | Renamed stations in the coordinate file (datameet uses old codes) | `PRYJ` listed as `ALD` | Looked up through the renames table: 15 stations | data card |
| E6 | Station with no coordinates at all | 7 stations | Nearest station with coordinates on the same route, by distance along the route | `test_every_window_stop_has_a_cell` |
| E7 | Impossible delays (scraping errors) | up to 525,592 min | Outside [−120, 1440] → empty (405 in candidate trains). Early arrivals down to −120 are **kept** | `test_delay_range` |
| E8 | Empty delay ("no report") | 4.88% | Never filled in. No training row uses an empty value as input or label | `test_label_after_as_of` (labels exist) |
| E9 | Duplicate (date, train, station) after alignment | 0 found | Keep the first, count the rest | `test_one_row_per_run_stop` |
| E10 | Event times going backwards within a run | 2.85% of runs have exactly 1 bad pair | Empty whichever stop of the pair leaves the run in order. If neither does, or there is more than 1 bad pair, the run is excluded (0.44%) | `test_event_times_in_order` |
| E11 | A huge jump at the **last** reported stop that nothing confirms | e.g. 9–32 min late all the way, then 1,323 min at CNB after a 37-min section; 148 cases (76 on scope trains) | A last reported delay more than 300 min above the previous stop becomes empty. Big jumps **mid-route are kept**: they persist into the next stop, so they are real fog holds | `test_no_unconfirmed_last_stop_spike` |
| E12 | Origin vs other stops | Origin has no arrival time | The origin's delay is a **departure** delay; every other stop's is an **arrival** delay. Scheduled time uses departure at the origin and arrival elsewhere | design.md §4 step 2 |
| E13 | Overnight and multi-day timetables | `arrival_day` 1–4 | Scheduled time = journey date 00:00 IST + (day − 1) days + time | R4, `test_event_times_in_order` |
| E14 | Schedule times going backwards, or departure before arrival | 0 trains | Such a train would be excluded | data card |
| E15 | Cancelled runs (no flag in the data) | — | A run with < 50% of its window stops reported is excluded: 576 of 33,054 | data card |
| E16 | Trains with too little history | — | Scope needs ≥ 200 training dates with data: 322 candidates → 92 | data card |
| E17 | A run crossing a split boundary | A run starting 31 Dec ends 1 Jan | Splits are by **journey (start) date**; a run belongs to one split entirely | `test_splits_by_date` |
| E18 | Two trains with the same station code in one route | — | Name-based fixing (E3) only uses names that appear once in the route | E3 |

---

## 3. Time and timezone edge cases

| # | Edge case | How it's handled | Checked by |
|---|---|---|---|
| T1 | IST is UTC+5:30, so IST hours start at hh:30 UTC | All timestamps are UTC epoch seconds. Weather `hour_ts` = the UTC second the **IST** hour starts. Feature hours are computed in IST | `test_inputs_not_after_as_of` (weather hour within 1 h before `as_of`) |
| T2 | Train and target have the same event time | 39 pairs | Dropped, so every label is strictly after `as_of` | `test_label_after_as_of` |
| T3 | Runs that start on the last test day go on for up to 3 days | Weather fetched to test end + 3 days (until 10 Feb). Before the fix, 1,473 test rows had no weather | `test_inputs_not_after_as_of` (no missing weather) |
| T4 | India has no daylight saving | No DST handling needed | — |

---

## 4. Weather edge cases (`pipeline/fetch_weather.py`)

| # | Edge case | How it's handled |
|---|---|---|
| W1 | Free API rate limit (600 call units a minute; a 1-year request costs ~26) | 3.5 s pause between cells; on HTTP 429 or 5xx it waits 60 s, 120 s … and retries up to 6 times |
| W2 | Interrupted download | One cache file per cell; a re-run fetches only missing cells, or cells cached for a different date range |
| W3 | A cell with missing hours or an empty variable | The script stops with an error naming the cell. Checked: 154 cells × 8,832 hours, no gaps |
| W4 | The API's fog codes (45/48) never appear; `visibility` is empty in the archive | Fog **proxy** instead: RH ≥ 95%, wind ≤ 10 km/h, temp − dew point ≤ 1 °C, no rain, temp ≤ 20 °C |
| W5 | Is the proxy real? | It follows the fog season: 0% of cell-hours from Apr to Sep, ~23% in Dec and Jan. At Kanpur it gives exactly the design's counts (2 / 149 / 131 / 32 hours) from two different Open-Meteo endpoints |
| W6 | Visibility from the Historical Forecast endpoint | **Rejected:** constant 24,140 m (the model's cap) every hour of Feb–Apr 2025, and in fog months 167 of its 175 sub-1 km hours are already proxy hours |
| W7 | Weather from the future | Only the hour containing `as_of` and earlier are used. Rolling windows (rain over 3 h, fog over 12 h) look backward only |

---

## 5. Training-row edge cases (`pipeline/build_rows.py`)

| # | Edge case | How it's handled | Checked by |
|---|---|---|---|
| B1 | Random extra targets must be the same on every rebuild | Seed = first 8 bytes of sha256(`train|date|i`), never Python's `hash()`; input order doesn't matter | `test_deterministic` |
| B2 | `delay_trend` at the first stop inside the window | Uses the previous reported stop anywhere on the route, so `stops.parquet` keeps every stop | design.md §5.2 |
| B3 | History windows near the start of the data | Needs ≥ 2 past values, otherwise empty (~2% of rows) | data card |
| B4 | History must not include today's or future runs | `recent_*`: dates d−10 … d−4 only. `last3_*`: only earlier runs whose event at j was **before `as_of`** | `test_recent_delay_uses_only_old_dates`, `test_recent_delta_uses_only_old_dates`, `test_last3_uses_only_runs_that_passed_j_before_as_of` |
| B5 | Other trains' reports must be in the past | Window [`as_of` − 2 h, `as_of`), strict at the end, so this train's own report at i is excluded | `test_network_features_use_only_earlier_reports` (brute force) |
| B6 | One bad report swinging a small window | Other trains' delay clipped to [−120, 600], delay change to [−60, 180] | same test |
| B7 | Station with no other trains in the window | Count = 0, means = empty (not 0) | same test |
| B8 | Path between i and j includes stops with no report | The path comes from the full timetable (`routes.parquet`), not from the reports | same test |
| B9 | Running sums over ~3M reports in float32 | Gave wrong means (4.0 instead of 3.5); fixed to float64. Found by B5's brute-force test | same test |
| B10 | Same date in two splits | Impossible by construction | `test_no_date_in_two_splits` |
| B11 | Label leaking into inputs | Labels (`label_delta`, `delay_j`, `target_ts`) are separate columns and not in any feature list | `fogmode/features.py` lists |

Rows built: **1,055,393** (train 945,805 · validation 51,662 · test 57,926). Missing share per input is in the data card; the highest is `delay_trend_3` at 15% (empty early in a run, as expected).

---

## 6. Automated tests

| Test | File | What it proves |
|---|---|---|
| `test_delay_range` | test_data.py | No delay outside [−120, 1440] |
| `test_event_times_in_order` | test_data.py | Event times never go backwards within a run |
| `test_every_window_stop_has_a_cell` | test_data.py | Every stop near Kanpur has a weather cell |
| `test_splits_by_date` | test_data.py | Each run is in one split, and each split stays inside its dates |
| `test_one_row_per_run_stop` | test_data.py | No duplicate (run, stop) |
| `test_no_unconfirmed_last_stop_spike` | test_data.py | Rule E11 is applied |
| `test_label_after_as_of` | test_leakage.py | Every label happens after the prediction time |
| `test_inputs_not_after_as_of` | test_leakage.py | Previous report and weather hour ≤ `as_of`; no row without weather |
| `test_recent_delay_uses_only_old_dates` | test_leakage.py | `recent_delay_j` recomputed by hand on 300 rows |
| `test_recent_delta_uses_only_old_dates` | test_leakage.py | `recent_delta_ij` recomputed by hand on 200 rows |
| `test_last3_uses_only_runs_that_passed_j_before_as_of` | test_leakage.py | `last3_*` recomputed by hand on 200 rows |
| `test_network_features_use_only_earlier_reports` | test_leakage.py | Other-train inputs recomputed by brute force on 200 rows |
| `test_no_date_in_two_splits` | test_leakage.py | No journey date in two splits |
| `test_deterministic` | test_leakage.py | Rebuilding from shuffled input gives identical rows |

The tests skip, rather than fail, on a machine where `data/` hasn't been built.

---

## 7. Not validated (known gaps)

- **Licence:** the Kaggle dataset states none; academic use only, never committed.
- **Ground truth:** we can't check the scraped delays against NTES itself. Partly manual station reporting means some errors are invisible to these checks.
- **Timetable changes during the year:** the schedule is one copy. 96.7% of runs are perfectly in order, which suggests revisions are rare, but they can't be ruled out (design.md §10 item 8).
- **Fog is a proxy** on a ~25 km grid, not measured fog.
- **Cancellations:** no flag; only approximated by the 50% coverage rule (E15).
- **Serving-side features:** the live-app versions (`build_features`) don't exist yet. Member 3's parity test will check them against these rows.
