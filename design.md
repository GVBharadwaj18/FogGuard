# Fog Mode India: final design and implementation plan

**What this is.** Two parts that share one code package:

1. **Delay predictor (the ML part).** It learns from one year of real Indian Railways data. Given a train's latest reported delay at one station, it predicts the arrival delay at a later station, with a likely range (10th–90th percentile).
2. **Fog Mode app (the AWS part, required by the hackathon).** A passenger registers a two-train journey that changes at **Kanpur Central (CNB)**. The app re-checks the connection every tick and emails an alert when it is at risk, plus the next train that can still be caught. It runs on EventBridge, Lambda, DynamoDB and SNS.

The app **replays real recorded data** from 19 Jan to 7 Feb 2026. That period is held out, so the model never trains on it. There is no legal public live feed for Indian trains; see "Not used, and why" in Section 2.

Everything below is decided. All data is downloaded and checked (18 Dec 2026); the results are in Section 2.

---

## 1. Fixed decisions

| Topic | Decision |
|---|---|
| Railway | Indian Railways only |
| Delay data | Kaggle "Indian Railways - Delay Dataset" (RXYDENXD), 8 Feb 2025 – 7 Feb 2026 |
| Weather data | Open-Meteo Historical Weather API (hourly, free, no key) |
| Station coordinates | datameet/railways `stations.json` |
| Holidays | DoPT (Government of India) gazetted holiday lists for 2025 and 2026, typed into `config/holidays.csv` |
| Hub station | Kanpur Central, code `CNB` |
| Trains in scope | Train numbers starting with 1 or 2 (long-distance Mail/Express/Superfast) that stop at CNB and have at least 200 journey dates in the training period |
| Stations in scope | On each of those trains, the stops within 500 km of CNB along its route (by `distance_from_origin`) |
| What is predicted | Δ = delay at a later station j − delay at the current station i (minutes) |
| Model | LightGBM quantile regression (0.1 / 0.5 / 0.9), compared with 2 baselines and Ridge |
| Split | By journey date. Train: 2025-02-08 … 2025-12-31. Validation: 2026-01-01 … 2026-01-18. Test: 2026-01-19 … 2026-02-07 |
| Transfer time at CNB | Fixed at 15 min (`min_transfer_min`) |
| App data | Replay of the test period |
| Alerts | Email through SNS (no SMS) |
| Deployment | AWS SAM, Python 3.13 Lambdas |
| Local tools | Python 3.13, pandas, pyarrow, scikit-learn, lightgbm, requests, kaggle CLI, matplotlib, pytest |

---

## 2. Datasets

### D1. Delay and timetable: Kaggle "Indian Railways - Delay Dataset"

- **URL:** https://www.kaggle.com/datasets/rxydenxd/indian-railways-delay-dataset
- **Download:** the **Download** button on the Kaggle page (free account), unzipped into `data/raw/`. Alternatively: `kaggle datasets download -d rxydenxd/indian-railways-delay-dataset -p data/raw --unzip`.
- **Source:** scraped by the dataset author from etrain.info, which shows NTES-derived running status. It is **real recorded data, not simulated.**
- **Coverage:** 8 Feb 2025 – 7 Feb 2026. About 38.4 million station-level delay rows, about 7,000 trains. This spans the monsoon and the Dec–Jan fog season.
- **Confirmed from the Kaggle page (18 Dec 2026):**
  - 4 files with 20 columns in total.
  - `combined_delay.csv` is 1.02 GB, with columns `date, station_no, station_name, delay, train_no`.
  - `date` is written `YYYY-MM-DD` and runs from 2025-02-08 to 2026-02-07.
  - `station_no` runs from 1 to 121.
  - 8,227 different station codes.
  - `delay` runs from −120 to about 526k minutes, and some cells are empty.
  - `train_no` is a **5-digit, zero-padded code** (for example `00961`), so it must be read as text.

| File | Columns | How we use it |
|---|---|---|
| `combined_delay.csv` | `date, station_no, station_name, delay, train_no` | **Labels and the train's current delay.** `delay` is in minutes: departure delay at the origin (`station_no = 1`), arrival delay at every later stop |
| `combined_schedule.csv` | `station_no, station_name, distance_from_origin, arrival_day, arrival_time, departure_day, departure_time, train_no` | Stop order, distance, scheduled times |
| `train_details.csv` | `train_no, train_name, type_code` | Train class (a model input) |
| `station_full_names.csv` | `station_name, station_full_name, station_zone, station_address` | Station names in messages |

**Known facts about the data**, found by two public projects that worked on it (uplakshya07/indian_railway_delay, riya34-k):

| Fact | What we do about it |
|---|---|
| About 4.9% of `delay` values are empty, clustered by station and date | Empty means "no report". No row is built from an empty value, and nothing is filled in |
| Delays from −120 to 525,592 min | Values outside [−120, 1440] become empty (scraping errors). Early arrivals down to −120 are kept |
| About 18% of delay rows have a `station_name` that differs from the schedule at the same `station_no` | The alignment rule in Section 4, step 3 |
| 272 `train_no` values appear more than once in `train_details.csv` | Those trains are excluded |
| No "cancelled" flag | A run with no valid delays inside the window counts as not run and is excluded |
| Licence not stated on the pages we could read | Raw data is never committed to git (`data/` is in `.gitignore`). The source is cited. Use is limited to this academic/hackathon project |

**Download-day checks: all passed on 18 Dec 2026**, against the files in `data/raw/`:

1. **Column names:** all four files match the table above exactly. `config/columns.json` is not needed.
2. **Meaning of `date`: it is the journey start date.**
   - Of 1,537 multi-day trains that don't run daily, 100% of their (train, date) groups include `station_no` 1.
   - If the date changed at each station, groups made only of later stops would exist. None do.
3. **`CNB` exists:** 436 trains stop there.

**Other facts measured on the real files:**

| Check | Result | Rule |
|---|---|---|
| Row counts | delay 38,428,703 · schedule 172,112 (8,673 trains) · train_details 8,992 · station names 8,963 | |
| `train_no` format | 5-digit in `combined_delay` and `combined_schedule`, but **not zero-padded in `train_details.csv`** (605 four-digit, 2 three-digit) | Pad `train_details.train_no` to 5 digits before joining. After padding, every schedule train is found |
| Duplicate `train_no` in train_details | 272 numbers (544 rows) | Excluded |
| `type_code` values | PASS-TRAINS 4,538 · EXP-TRAINS 2,255 · SF-TRAINS 1,382 · PRM-TRAINS 448 · T18-TRAINS (Vande Bharat) 198 · SHT-TRAINS (Shatabdi) 64 · GRB-TRAINS (Garib Rath) 54 · RAJ-TRAINS (Rajdhani) 53 | Used as the category input |
| Empty `delay` | 1,874,271 (4.88%) | |
| `delay` outside [−120, 1440] | 15,073 (0.04%); max 525,592 | Set to empty |
| Early arrivals (negative delay) | 773,174 | Kept |
| Duplicate (date, train, station_no) | 0 | |
| Schedule: duplicate stops / bad time formats | 0 / 0 | |
| Delay rows whose `station_name` differs from the schedule at the same `station_no` | 6,714,008 of 37,212,999 matched rows (18.04%) | The alignment rule in Section 4, step 3 |
| Renamed stations in the schedule | Uses the new codes: `PRYJ`, `DDU`, `VGLJ` (not `ALD`, `MGS`, `JHS`) | The renames table (D3) |
| Renamed stations in `combined_delay` | Mostly new codes, but `JAIS`, `KCJ` and `FTG` (now `GUGD`, `JAIC`, `THWM`) keep their **old** codes all year: 6,623 / 2,190 / 2,190 rows | Old → new mapping before alignment (Section 4, step 3). Without it those 3 window stations have no data |
| **Scope preview** (Section 3 rules) | **92 trains, 247 stations, 1,364 train-stops in the window** | Phase 2 recomputes these exactly |

**Second round of checks** (18 Dec 2026), on the 322 trains that pass the first-digit and duplicate rules and stop at CNB, and on the 92 scope trains:

| Check | Result | Meaning |
|---|---|---|
| Schedule times or distances going backwards; departure before arrival; hours > 23 | 0 / 0 / 0 / 0 | The schedule is clean |
| Station alignment (Section 4, step 3) | 64.50% exact, 31.94% fixed by name, **3.56% dropped** | The rule works. The mismatch share is a flat ~31.5% in every month, and the stop counts per run equal the schedule's. So it's a fixed numbering difference for some trains, not a timetable change |
| Days with no data, 2025-02-08 … 2026-02-07 | **0** | No gaps in the calendar |
| Runs per month (scope trains) | ~2,700–2,800 per full month; Feb 2025 has 1,739 (from the 8th); Feb 2026 has 614 (1–7 Feb) | Even coverage all year |
| CNB delay values per split | train 29,164 · validation 1,575 · test 1,757 | Enough in every split |
| Median CNB delay per split | train 16 min · **validation 33 min** · test 17 min | Early January (peak fog) is visibly worse, so the validation period does test the winter effect |
| Event times out of order within a run | 96.47% of runs have none; 3.47% have exactly 1 (that stop is set to empty); 0.06% have more (run excluded) | Matches the rule in Section 4 |
| Possible backtest journeys at CNB (Section 7.6 rules, validation + test) | 583 timetable pairs → ~20,600 journeys with both CNB delays present | Plenty for the backtest |

### D2. Weather: Open-Meteo Historical Weather API

- **Endpoint:** `https://archive-api.open-meteo.com/v1/archive`
- **Hourly variables:** `temperature_2m, relative_humidity_2m, dew_point_2m, precipitation, wind_speed_10m`
- **Settings:** `timezone=Asia/Kolkata`, dates 2025-02-08 … 2026-02-10. That is 3 days past the test end, because runs that start on 7 Feb continue for up to 3 days; without them, 1,473 test rows had no weather.
- **Licence:** CC BY 4.0 (attribution in the README); the free tier is for non-commercial use.
- **Coverage:** one request per weather cell. Each station is put in the cell given by rounding its lat/lon to the nearest 0.25°, which matches the underlying ERA5 grid.
- **Rate limits:** the free API allows 10,000 call-equivalents per day, and a one-year request counts as several. The script pauses 2 s between cells and caches each cell to `data/raw/weather/<cell>.parquet`, so a re-run never fetches twice.

**Tested on 18 Dec 2026** for Kanpur, Prayagraj and Delhi:
- Full hourly data, no gaps (8,760 hours for the year at Kanpur).
- `weather_code` fog values (45/48) **never appear**, even in January.
- `visibility` is **empty** in the archive.
- So neither is used. Fog is detected with this fixed proxy:

> **fog_proxy = 1** when relative humidity ≥ 95%, wind ≤ 10 km/h, temperature − dew point ≤ 1 °C, precipitation = 0, and temperature ≤ 20 °C.

At Kanpur, the proxy gives:

| Period | Fog-proxy hours | Days |
|---|---|---|
| Feb–Oct 2025 | 0 | 0 |
| Nov 2025 | 2 | 1 |
| Dec 2025 | 149 | 19 |
| Jan 2026 | 131 | 19 |
| 1–7 Feb 2026 | 32 | 5 |

This matches the known North Indian fog season. It is a proxy, not measured fog, and the report says so.

**Visibility checked and not used (18 Dec 2026).** Open-Meteo's *Historical Forecast* API does return `visibility`, but at Kanpur:
- it is a constant 24,140 m (the model's cap) for every hour of Feb–Apr 2025, so its meaning changes during the training period;
- in the fog months, 167 of its 175 hours under 1 km are already fog-proxy hours.

So it adds almost nothing. The same endpoint also gives exactly the same fog-proxy counts as the archive (2 / 149 / 131 / 32), which confirms the table above.

**Why not Kaggle weather or IMD.** Kaggle's Indian weather sets are city-level daily summaries, too coarse for stations along a route. IMD station data is paid and takes weeks to arrive.

### D3. Station coordinates: datameet/railways

- **File:** `https://raw.githubusercontent.com/datameet/railways/master/stations.json`. A GeoJSON file of stations, each with `code`, `name`, `zone`, `state` and `[lon, lat]`.
- **Age:** gathered in 2016. Station *locations* don't move, so age doesn't matter for coordinates.
- **Licence:** the repo has no licence file. We use coordinates only and cite the source.
- **Checked on 18 Dec 2026:**
  - 8,990 stations, 8,697 of them with coordinates.
  - `CNB`, `NDLS`, `DLI`, `ANVT`, `GZB`, `TDL`, `ETW`, `FTP` and `LKO` are present.
  - Stations renamed after 2016 appear under their **old** code: `PRYJ` is listed as `ALD` (Allahabad Jn), and `DDU` as `MGS` (Mughal Sarai Jn).
- **Renamed codes:** `config/station_renames.csv` (`new_code, old_code, new_name, old_name`) maps a dataset code to the old datameet code before the lookup. **It has 15 rows and is complete for the scope.**
  - Before renames, 12 of the 247 in-scope stations had no coordinates.
  - Each was matched through its full name in `station_full_names.csv` to an old code that has coordinates. Examples: Prayagraj Sangam ← Daraganj, Jais City ← Kasimpur Halt (2 km from Jais), Tapeshwarnath Dham ← Fursatganj.
  - `PRYJ`, `DDU` and `VGLJ` are included too.
  - Every old code has coordinates, and every new code appears in the schedule.
- **Fallback:** a station with neither its own nor a renamed entry takes the coordinates of the nearest station on the same train's route that has them, by `distance_from_origin`. None are left in scope today. The rule stays in case the scope changes.

### D4. Holidays: DoPT gazetted holidays

- Source: DoPT O.M. F.No. 12/2/2023-JCA dated 09.07.2024 (holidays for 2025) and dated 03.07.2025 (holidays for 2026), "Holidays to be observed in Central Government Offices".
- Only **Annexure-I**, the gazetted holidays for Delhi/New Delhi offices, is typed into `config/holidays.csv` with columns `date, name`. It is the one national list, and the corridor starts in Delhi. Restricted holidays (Annexure-II) and state-chosen holidays are left out.
- **Done:** `config/holidays.csv` has 17 rows for 2025 and 17 for 2026.
  - The DoPT PDFs couldn't be downloaded, so the lists were copied from republished copies of the same orders: staffnews.in for 2025, and staffnews.in and gconnect.in for 2026. The two 2026 copies agree row by row.
  - Every printed weekday matches the real calendar date.
  - In 2025, Gandhi Jayanti and Dussehra share 2 Oct.
- Used for one input: `holiday_window` = 1 when the journey date is within ±2 days of a gazetted holiday.

### Not used, and why (decided, not pending)

| Source | Reason |
|---|---|
| NTES or third-party live status (scraping) | No public API; the terms of service don't allow automated scraping. The app replays D1 instead |
| RSTGCN (`KoyenaChowdhury/RSTGCN`) | Public, but it is a station graph with older codes and no per-run delays. `combined_schedule.csv` already gives distances along each route |
| Gaurav–Srivastava research data | Not publicly released |
| data.gov.in timetable | Download missing; the copy is from 2015 |
| Kaggle "Indian Railway Delay Dataset" (vishwassrivastava1) | **Simulated** by its author, so not real data |
| etrain.info / runningstatus.in average-delay pages | Averages, not per-run records |
| IMD station data | Paid and slow |
| Maintenance blocks, signal failures, accidents, freight traffic | No structured public data. Listed as a limitation |
| Train coach-sharing (inbound rake) links | No reliable public source |

---

## 3. Scope: trains, stations, dates

1. **Trains:** `train_no` starts with 1 or 2, appears exactly once in `train_details.csv`, stops at `CNB`, and has valid delays on at least 200 journey dates between 2025-02-08 and 2025-12-31.
   - Excluded: specials (0xxxx), passenger trains (5xxxx), MEMU/EMU (6xxxx) and DEMU (7xxxx).
2. **Window:** for each train, the stops whose `distance_from_origin` is within 500 km of CNB's. This covers the Delhi–Kanpur–Prayagraj main line and the branches around Kanpur, all inside the fog belt.
3. **Runs:** a run is (`train_no`, `journey_date`). It is kept if at least 50% of its window stops have a valid delay.
4. **Splits by journey date.** A run belongs entirely to one split.

| Split | Dates | Purpose |
|---|---|---|
| Train | 2025-02-08 … 2025-12-31 | Fitting. Includes the December fog days |
| Validation | 2026-01-01 … 2026-01-18 | Early stopping, model and threshold choice |
| Test | 2026-01-19 … 2026-02-07 | Used once for the final report; also the app's replay data |

The exact counts (trains, stations, runs, rows) are printed by Phase 2 and recorded in `reports/data_card.md`.

---

## 4. Data preparation (Phase 2): exact steps

1. **Load** the four CSVs, reading `train_no` and `station_name` as text (so `00961` keeps its leading zeros). Pad `train_details.train_no` to 5 digits with leading zeros. `journey_date` = `date` (confirmed to be the start date). Then filter to the scope trains (Section 3): the first digit of the 5-digit `train_no` must be 1 or 2.
2. **Schedule.**
   - Exclude a train if it has duplicate `station_no` values.
   - Exclude a train if its scheduled times decrease along `station_no`.
   - Scheduled time at a stop = journey_date 00:00 IST + (day − 1) days + time. The origin uses departure, other stops use arrival.
3. **Align delay rows to the schedule**, matching on (`train_no`, `station_no`):
   - first map pre-rename codes in the delay rows to their new codes (`config/station_renames.csv`), but only old codes the schedule never uses itself;
   - if `station_name` matches, keep the row;
   - otherwise, if that `station_name` appears exactly once in the train's schedule, take that stop's `station_no`;
   - otherwise drop the row.
   - All three outcomes are counted in the data card.
4. **Clean delays.**
   - Values outside [−120, 1440] become empty.
   - A run's **last reported** delay that is more than 300 min (`last_stop_jump_max`) above the previous reported stop becomes empty. Nothing after it can confirm it. Such jumps happen at 0.23% of last stops vs 0.027% of other stops, and the large jumps elsewhere persist into the next stop (real holds), while these don't. Example: a run 9–32 min late all the way, then 1,323 min at CNB after a 37-min section.
   - Duplicate (journey_date, `train_no`, `station_no`) rows: keep the first and count the rest.
5. **Event time:** `event_ts = scheduled time + delay`. This is when the train passed that stop, and it becomes the prediction time (`as_of`) for rows observed there.
6. **Coordinates and cells:** D3 coordinates, gap-filling as described, then `cell_id` = lat/lon rounded to 0.25°.
7. **Weather:**
   - Fetch D2 for each unique cell.
   - Compute `fog_proxy` per hour.
   - Compute `precip_3h` (sum of the current and previous 2 hours) and `fog_hours_12h` (fog-proxy hours in the current and previous 11 hours).
8. **Holidays:** `holiday_window` per journey date, from D4.
9. **Recent history** (`recent_delay_j`): the mean delay of this train at stop j over journey dates d−10 … d−4.
   - d−4 is the latest date used, so even a 3-day run from an earlier date has finished before the current run.
   - Left empty if there are fewer than 2 values.
   - For validation and test dates this may use earlier validation or test dates. That is allowed: those days are in the past at `as_of`, and a live system would have them. What must never touch validation or test data is anything *fitted* (B1 tables, Ridge scaling, the models, thresholds).
10. **Outputs:**
    - `data/interim/delay.parquet`: `combined_delay.csv` converted once by `check_raw.py`, so no step holds the 1 GB CSV in memory;
    - `data/processed/stops.parquet` (one row per run and stop, for **every** stop of a scope train, with an `in_window` flag; `delay_trend` needs the stop before the window);
    - `weather_hourly.parquet`;
    - `stations.parquet`;
    - `reports/data_card.md`: sources, licences, counts, everything dropped and why, and the Phase 1 check results.

**Automatic checks** (`tests/test_data.py`):
- no delay outside [−120, 1440];
- event times never go backwards along a run (equal times are allowed). If exactly 1 pair is out of order, the later or the earlier stop of that pair is emptied, whichever leaves the run in order; if neither does, or more than 1 pair is out of order, the run is excluded. All cases are counted;
- every stop has a `cell_id`;
- no run appears in two splits.

---

## 5. Prediction problem

### 5.1 Rows and label
- One row = (run, observed stop i, target stop j), with i before j, both inside the window, both delays valid, and j's event time strictly after i's (39 pairs with equal times are dropped, so every label is in the future at `as_of`).
- **Targets for each i:**
  - CNB, if CNB is after i (the app's key prediction);
  - plus 2 other later stops, picked at random with a seed = first 8 bytes of sha256(`"<train_no>|<journey_date>|<i>"`), so every horizon is covered and rebuilds give the same rows. Python's built-in `hash()` must not be used: it changes on every run.
- **Label:** Δ = delay_j − delay_i, in minutes.
- **Prediction time:** `as_of` = `event_ts` at i.
- **Predicted delay at j** = delay_i + predicted Δ.

### 5.2 Inputs

Every input is known at `as_of`.

**FEATURES_V1 (no weather):**

| # | Input | Definition | Known when |
|---|---|---|---|
| 1 | `delay_i` | Current delay at i (min) | At `as_of` |
| 2 | `is_origin_obs` | 1 if i is the origin (departure delay) | Timetable |
| 3 | `delay_trend` | delay_i − delay at the previous stop with a valid delay, anywhere on the route, also before the window (empty if none). So the app must replay reports from **all** stops of scope trains, not only window stops | Before `as_of` |
| 4 | `stops_ahead` | station_no(j) − station_no(i) | Timetable |
| 5 | `dist_ahead_km` | distance(j) − distance(i) | Timetable |
| 6 | `sched_run_min` | Scheduled time at j − scheduled time at i | Timetable |
| 7 | `sched_min_per_km` | `sched_run_min` / max(`dist_ahead_km`, 1). Shows built-in slack | Timetable |
| 8 | `j_is_final` | 1 if j is the train's last stop (timetables often pad the end) | Timetable |
| 9 | `type_code` | From `train_details.csv`, as a category | Timetable |
| 10 | `hour_ist` | Hour of `as_of` | At `as_of` |
| 11 | `day_of_week` | Of `as_of` | At `as_of` |
| 12 | `holiday_window` | ±2 days of a gazetted holiday | Published in advance |
| 13 | `recent_delay_j` | This train's mean delay at j, journey dates d−10 … d−4 | Before the journey |

**FEATURES_V2 = V1 + weather.** Weather is taken from the hour `as_of` falls in, using hourly values for that hour and earlier only.

| # | Input | Definition |
|---|---|---|
| 14 | `temp_i` | Temperature at i's cell |
| 15 | `rh_i` | Relative humidity at i's cell |
| 16 | `wind_i` | Wind speed at i's cell |
| 17 | `precip_3h_i` | Rain over the last 3 h at i's cell |
| 18 | `fog_hours_12h_i` | Fog-proxy hours over the last 12 h at i's cell |
| 19 | `fog_j_now` | Fog proxy at j's cell *at the `as_of` hour*. This is the weather there now, not when the train arrives |

**Deliberately not inputs:**
- `month` and day of year: the test months never appear in training, and season is carried by weather.
- Anything measured at or after j: its delay, its weather when the train arrives.
- Averages over the whole run.
- Any fitted value computed using validation or test dates (see Section 4, step 9).
- Time since the last report. Rows exist only at report times, so the model never sees a stale report. At runtime, Section 7.1's "not arrived yet" rule covers the risk side, and the backtest reports results by minutes since the last report (limitation 9).

**The leakage test** (`tests/test_leakage.py`) checks:
- every input's source time ≤ `as_of`;
- every label time > `as_of`;
- `recent_delay_j` and `recent_delta_ij` use only dates ≤ d−4 (recomputed on a sample);
- `last3_*` uses only earlier runs whose event at j is before `as_of` (recomputed on a sample);
- the network inputs count only other trains' reports in [`as_of` − 2 h, `as_of`) (recomputed by brute force on a sample);
- every row has weather for its `as_of` hour;
- no journey date appears in two splits.

**Note on reanalysis weather.** ERA5 values are calculated after the fact, but they describe conditions *at that hour*. In a live system they would be replaced by current observations at the same moment, so using them is not looking ahead.

### 5.3 Extra input groups (all built by `build_rows.py`, all known at `as_of`)

These come from the same four datasets. Each group is a candidate: it is kept only if it passes the group gate in Section 6.3. The lists are `EXTRA_GROUPS` in `fogmode/features.py`.

| Group | Inputs | Definition | What the app needs at runtime |
|---|---|---|---|
| **history_fresh** | `last3_delta_ij`, `last3_delay_j` | Mean Δ(i→j) and mean delay at j over this train's last 3 earlier runs (up to 10 days back) **whose event at j was before `as_of`**. At least 2 runs, else empty | RUN states of the last 10 journey dates (loader pre-loads 10 days before the replay start) |
| history | `recent_delta_ij`, `recent_delay_i` | As `recent_delay_j`, for Δ(i→j) and for i (dates d−10 … d−4) | Same |
| **regime** | `corridor_change_24h`, `corridor_delay_24h` | Mean delay change and mean delay of every report at any window station over [`as_of` − 24 h, `as_of`) | One running aggregate item |
| **network** | `j_others_delay_2h`, `j_others_change_2h`, `j_others_n_2h`, `path_others_change_2h`, `path_others_n_2h` | Other trains' reports in [`as_of` − 2 h, `as_of`) at j, and at every stop after i up to j on this train's route. Delay clipped to [−120, 600], change to [−60, 180]. The pool is **all 2,479 trains** that stop at a window station, not only the 92 in scope | IngestFn ingests those trains' reports too; per-station recent items |
| **schedule** | `dwell_ahead_min`, `j_sched_hour`, `route_frac_i`, `j_zone`, `j_traffic` | Scheduled halts strictly between i and j; IST hour of j's scheduled time; share of the route done at i; j's zone; number of timetabled trains stopping at j | SCHED and STATION items |
| **run** | `max_delay_so_far`, `origin_delay`, `delay_trend_3`, `n_missing_before` | Highest delay up to i; delay at the origin; delay_i − the delay 3 reports earlier; stops before i with no report | RUN state |
| weather_path | `fog_frac_path_now`, `fog_hours_12h_j` | Share of stops after i up to j in fog-proxy cells at the `as_of` hour; fog hours at j's cell over the last 12 h | WEATHER items |

Supporting files from `prepare.py`: `reports.parquet` (other trains' reports at window stations: 2.76M rows), `routes.parquet` (every stop of every scope train, so the path includes stops with no report).

---

## 6. Models and evaluation

### 6.1 Candidates

| Name | What it is |
|---|---|
| **B0 persistence** | Δ = 0: the delay stays as it is now |
| **B1 historical quantiles** | q10 / q50 / q90 of Δ for (train, i, j) on the training dates. If fewer than 10 samples, those of (`type_code`, `stops_ahead` bucket 1 / 2–3 / 4–8 / 9+). If fewer than 10 there too, those of the `stops_ahead` bucket over all trains. q50 is the point prediction |
| **Ridge** | V1 inputs; `type_code` one-hot; numbers standardised; empty values → 0 plus a missing flag; α picked from {0.1, 1, 10} on validation |
| **LGBM-V1** | LightGBM on V1 |
| **LGBM-V2** | LightGBM on V2 |
| **LGBM-V3** | LightGBM on V1 + the extra groups that pass the group gate (Section 6.3). Starting point: `FEATURES_V3` = V1 + history_fresh + regime + network + schedule + run |

**LightGBM settings:**
- objective `quantile`, α ∈ {0.1, 0.5, 0.9}, one model each;
- `num_leaves` 63, `learning_rate` 0.05, `min_data_in_leaf` 200, `feature_fraction` 0.9;
- up to 2,000 trees, with early stopping after 100 rounds without improvement on validation;
- `type_code` and `j_zone` as categorical inputs;
- predicted quantiles are sorted so they can't cross.

The 0.5 model is the point prediction; 0.1 and 0.9 give the range.

### 6.2 Metrics

All metrics are computed on Δ and on predicted delay at j.

| Metric | Notes |
|---|---|
| **MAE (min)**, primary | Overall, and for CNB targets only |
| RMSE (min) | |
| R² | **On Δ only.** R² on absolute delay is inflated by persistence |
| Category accuracy and macro-F1 | Categories of predicted delay at j: ≤15 / 16–60 / 61–180 / >180 min. Confusion matrix included |
| q10–q90 coverage | Should be 75–85% (80% target) |
| Breakdowns | `stops_ahead` bucket, `type_code`, `fog_proxy` at i (0/1), the 10 busiest target stations, each test week |
| 95% intervals | For MAE and for each gate comparison: 1,000 bootstrap resamples **over journey dates** (validation has 18 dates, test 20, so date-to-date weather swings dominate) |

### 6.3 Gates (fixed in advance)

Only two kinds of model can ship, because the app needs a range: a LightGBM model or B1. B0 and Ridge are reported for comparison only.

0. **How inputs are chosen: rolling folds, not the validation window alone.** The fog season changes week to week (Section 6.5), so a single 18-day window can reject inputs that help or keep inputs that don't. Inputs are chosen on 3 folds:
   - each fold trains on rows up to 4 days before its window starts, so no training run overlaps it;
   - the windows are 1–14 Dec, 15–31 Dec, and 1–18 Jan (validation).

   **Group gate:** a group (Section 5.3, and the weather group) is added to V1 only if it lowers the mean fold MAE by at least 1% **and** lowers it in at least 2 of the 3 folds. Groups are added greedily, best first, until none passes. The result is LGBM-V3's input list.
1. **Weather check:** LGBM-V2 beats LGBM-V1 only if, across the folds, V2's MAE on rows with `fog_hours_12h_i` > 0 is **at least 5% lower** than V1's, and its overall MAE is not higher. The weather inputs also go through the group gate. If they fail both, the report says weather did not help. The best of V1, V2 and V3 is called LGBM*.
2. **ML check:** LGBM* ships only if its validation MAE is **at least 10% lower** than the better of B0 and B1. Otherwise B1 ships.
   - Both gates also need the bootstrap interval of the MAE difference (Section 6.2) to stay above 0. A gain that only shows up in some resamples doesn't count.
3. **The test set is evaluated once**, after both choices are frozen. Results go in `reports/model_report.md` whether they are good or bad.

### 6.5 Preview: what the inputs are worth (18 Dec 2026)

A quick check run while building the rows: one LightGBM median model per input set, 400 trees, 400k sampled training rows per fold, MAE on Δ in minutes. **Not the Phase 5 result:** no tuning, no intervals, and the test set was not touched.

| Input set | 1–14 Dec | 15–31 Dec | 1–18 Jan | Mean |
|---|---|---|---|---|
| B0 (Δ = 0) | 26.55 | 65.08 | 37.78 | 43.14 |
| V1 | 21.68 | 56.76 | 31.44 | 36.62 |
| V1 + weather (= V2) | 22.18 | 56.94 | 34.28 | 37.80 |
| V1 + weather_path | 21.69 | 56.65 | 32.16 | 36.83 |
| V1 + run | 21.73 | 56.67 | 31.22 | 36.54 |
| V1 + schedule | 21.16 | 56.10 | 30.32 | 35.86 |
| V1 + regime | 21.49 | 51.69 | 33.32 | 35.50 |
| V1 + network | 21.02 | 52.22 | 30.88 | 34.71 |
| V1 + history (d−10 … d−4) | 20.74 | 51.30 | 31.67 | 34.57 |
| V1 + history_fresh | 20.22 | 46.97 | 30.86 | 32.68 |
| **V3** (V1 + history_fresh + regime + network + schedule + run) | 19.69 | 45.19 | 30.39 | **31.76** |
| All groups including weather | 19.48 | 44.14 | 31.29 | 31.64 |

What this shows:
- **V3 is 13% better than V1 and 26% better than B0** on average.
- **Fresh history is the biggest single gain.** The design's d−10 … d−4 window lags the fog regime by about a week. Weekly mean Δ was +43 and +61 min in the two worst December weeks, while that window still said +12 and +42. "The last runs that already passed j" follows the regime within a day.
- **Weather (V2) makes things worse.** The model learns "fog = big extra delay" from December, but by January the railway had adapted (the fog persisted, the extra delay shrank). Other trains' delays (network, regime) measure the effect of fog directly, so they carry the signal weather was meant to carry.
- **One window would have misled us.** Judged only on 1–18 Jan, "V1 alone is best" (31.37 in an earlier run), because that window is when fog was easing and every backward-looking input overshoots. Hence the folds in Section 6.3.

### 6.4 Export for Lambda
- `booster.dump_model()` is saved to `model/delay_q{10,50,90}.json`, plus `model/meta.json` holding:
  - the feature list and version;
  - the `type_code` category list;
  - each feature's training min/max;
  - the chosen model name.
- A ~30-line pure-Python tree walker evaluates the dumps, so Lambda needs no ML library.
- **Parity test:** walker vs `booster.predict` agree within 1e-6 on 1,000 validation rows.
- **Out-of-range rule:** if any input is outside its training min/max, that prediction falls back to B1.
- **B1 for Lambda:** `train/export.py` also writes `model/b1.json`. It holds B1's quantiles for every (train, i, CNB) pair plus the two fallback tables. It is bundled with EvaluateFn, which only ever predicts delay at CNB.

---

## 7. The Fog Mode app

### 7.1 Connection logic (`fogmode/risk.py`)

For a journey: leg 1 train arrives at CNB, then leg 2 train departs CNB.

- **A** (leg 1 arrival at CNB) = scheduled arrival + leg 1's delay at CNB.
- **D** (leg 2 departure from CNB):
  - CNB is leg 2's origin: D = scheduled departure + max(0, departure delay).
  - Otherwise: D = max(scheduled departure, scheduled arrival + arrival delay + 2 min). This 2-minute minimum stop is needed because the data has no departure times at intermediate stops.
- The connection is **made** when A + 15 min ≤ D. The same rule gives the backtest labels, so the predictions and the truth they are scored against use one definition.

**Delay distribution at CNB for a train:**

1. **Delay at CNB already reported:** that value, with no uncertainty.
2. **Passed CNB with no report** (a later stop reported, CNB empty): the delay at the first later reported stop.
3. **Latest report at a stop i before CNB and inside the window:** the shipped model's q10/q50/q90 of Δ, added to delay_i.
4. **No report yet, or the latest report is outside the window:** prior quantiles, i.e. the train's q10/q50/q90 delay at CNB on the training dates (at least 10 values, otherwise its `type_code` group's).

**p_miss**:
- Draw N = 2,000 samples per train. The random seed is the first 8 bytes of sha256(`"<journey_id>|<train_no>"`), so the same inputs always give the same answer.
- Sampling is a straight-line interpolation through the points:
  - u = 0 → q10 − (q50 − q10)
  - u = 0.1 → q10
  - u = 0.5 → q50
  - u = 0.9 → q90
  - u = 1 → q90 + 2(q90 − q50) (heavier late tail)
- Each sample is clipped to [−120, 1440].
- **Not arrived yet.** If a train hasn't reported at CNB or passed it (cases 3 and 4), its CNB event can't be in the past. Any sample that puts it before the current replay time is raised to the current replay time + 1 min. The same applies to leg 2's D. Without this, a silent train that is already overdue looks safer than it is.
- p_miss = share of sample pairs where A + 15 > D. A and D are treated as independent.

### 7.2 Alert policy (`fogmode/policy.py`)

Evaluated every tick (5 simulated minutes) for each active journey. Stored state: `OK`, `AT_RISK` or `ENDED`.

- "A known" or "D known" means case 1 or 2 of the delay list in Section 7.1: the train has reported at CNB or has passed it.
- "D known" is **not** the same as "leg 2 has left". For a train passing through, its CNB report is its *arrival*, and D is later. So "leg 2 has left" means D known **and** replay time ≥ D.

| # | Condition | Action |
|---|---|---|
| 1 | Replay time > leg 2 scheduled departure + 6 h | ENDED (EXPIRED), no message |
| 2 | A and D both known, A + 15 ≤ D | ENDED (CONNECTED), no message |
| 3 | (A and D both known, A + 15 > D) **or** (leg 2 has left, and leg 1 has neither reported at CNB nor passed it) | Email **MISSED** with plan B, then ENDED (MISSED). Sent at once, no cooldown |
| 4 | State OK, p_miss ≥ θ_alert on 2 ticks in a row, cooldown over | Email **AT_RISK** (p_miss, predicted delays, plan B); state AT_RISK |
| 5 | State AT_RISK, p_miss < 0.20 on 2 ticks in a row, cooldown over | Email **RECOVERED**; state OK |
| 6 | Otherwise | No change |

- θ_alert defaults to 0.50 and is chosen from {0.40, 0.50, 0.60} by the validation backtest (Section 7.6).
- The 0.20 all-clear threshold stays below every θ_alert option, so the gap between them stops flip-flopping.
- Cooldown: 30 simulated minutes between AT_RISK and RECOVERED emails.

**Plan B:**
- Candidates: trains in scope that run on that date, stop at CNB and then at the journey's destination, and are scheduled to leave CNB within 6 h after leg 2.
- For each, p_make = P(A + 15 ≤ D_candidate), using the same leg 1 samples.
- Choice: the earliest scheduled departure with p_make ≥ 0.80. If none, the message says "no reliable later train within 6 hours".
- "Runs on that date" means the train has at least one valid delay inside the window for that journey date in D1 (the same rule as "not run" in Section 2). Running days are published in the timetable in advance, so this is not future knowledge.

### 7.3 Architecture

```
EventBridge Scheduler (rate 1 min) ─┐
scripts/replay_fast.py (demo) ──────┤ {"advance_min": 5}
                                    ▼
                               IngestFn ── reads replay/<date>.jsonl from S3
                                    │      updates RUN state + CLOCK in DynamoDB
                                    │ PutEvents "TickIngested"
                                    ▼
                        fogmode-bus ──rule fogmode-evaluate──▶ EvaluateFn
                                                                │ predict → p_miss → policy
                                                                ▼
                                  TransactWrite JOURNEY META (+ NOTIFY#nnnn when emailing)
                                                                │ DynamoDB stream
                                                                ▼ (filter: INSERT, sk begins NOTIFY#)
                                                            NotifyFn ──▶ SNS fogmode-alerts ──▶ email

scripts/fogmode_cli.py ──SigV4──▶ JourneyApiFn (Function URL, AWS_IAM) ──▶ JOURNEY, USER items + SNS subscribe
```

**Simplified from the previous design:**
- the DynamoDB stream triggers NotifyFn directly (Lambda event filter) instead of an EventBridge Pipe;
- the route index and feed-health tracking are gone;
- there are no transfer profiles.

EventBridge is still used for the Scheduler, the bus and the rule.

### 7.4 DynamoDB table `fogmode` (keys `pk` / `sk`, on demand, stream on, TTL `expires_at`)

| Item | Key | Contents | Written by |
|---|---|---|---|
| Train schedule | `TRAIN#<train_no>` / `SCHED` | `type_code`, stops [`station_no`, `station_code`, `distance_km`, scheduled minutes from origin, `prior_q10/q50/q90`] | `scripts/load_tables.py` |
| Run state | `RUN#<train_no>#<journey_date>` / `STATE` | Reported delays {`station_no`: [`delay`, `event_ts`]}, `last_station_no`, `recent_delay` {`station_no`: value} | Loader (recent), IngestFn (reports) |
| Station | `STATION#<code>` / `META` | name, lat, lon, `cell_id` | Loader |
| Weather | `WEATHER#<cell_id>` / `<hour_ts>` | temp, rh, wind, `precip_3h`, `fog_proxy`, `fog_hours_12h` (test period only) | Loader |
| Clock | `CLOCK` / `REPLAY` | `as_of_ts`, version | IngestFn |
| User | `USER#<user_id>` / `PROFILE` | email, subscription ARN | JourneyApiFn |
| Journey | `JOURNEY#<id>` / `META` | user_id, journey_date, leg 1 and leg 2 `train_no`, destination code, state, streaks, last p_miss, plan B, `last_notified_ts`, version, `last_eval_ts`, `gsi1pk`=`ACTIVE` (removed at the end), `gsi1sk`=`<journey_date>#<id>` | JourneyApiFn, EvaluateFn |
| Notification | `JOURNEY#<id>` / `NOTIFY#<nnnn>` | kind, payload, `delivery_status` (PENDING / SENDING / SENT) | EvaluateFn, NotifyFn |

- **Index `gsi1`** finds active journeys.
- **For the Section 5.3 inputs** (only if those groups ship):
  - `STATION#<code>` / `RECENT` holds the reports of the last 2 h at that station (any train), written by IngestFn;
  - `CORRIDOR` / `RECENT24` holds running 24 h sums of delay and change over all window stations;
  - RUN states are kept for 10 journey dates, so `last3_*` can look back.
- **TTL** = wall clock + 3 days on JOURNEY, NOTIFY and USER items. Reference items (TRAIN, RUN, STATION, WEATHER, CLOCK) have no TTL.
- **Concurrency:** IngestFn and EvaluateFn are limited to 1 instance each.
- **Safe repeats:** the clock update requires the version just read. Journey writes require `version` and `last_eval_ts < as_of`. So a duplicate or late tick changes nothing.

### 7.5 Lambda functions

- **JourneyApiFn**
  - `POST /journeys {user_id, email, journey_date, leg1_train_no, leg2_train_no, destination_code}`.
  - Validates:
    - both trains are in scope, stop at CNB, and run on that date;
    - the destination comes after CNB on leg 2;
    - leg 2's scheduled CNB departure − leg 1's scheduled CNB arrival is between 15 min and 6 h.
  - Creates the journey with `attribute_not_exists` (a repeat request returns the same id) and subscribes the email with filter `{"user_id": [...]}`.
  - Also `GET` and `DELETE /journeys/{id}`.
- **IngestFn**
  - Normal tick `{"advance_min": 5}`: advances CLOCK by `advance_min`, then reads replay events with `event_ts` in (old, new] from the date files that range touches.
  - Jump `{"set_clock": "<ISO time>"}`, used by `replay_fast.py --start`: sets CLOCK and applies all events from the previous 3 days up to that time, so trains already running have their earlier reports.
  - In both cases it writes the events into RUN states, then publishes `TickIngested {as_of_ts}`.
  - `load_tables.py` sets the first CLOCK value to 2026-01-19 00:00 IST.
  - Missing reports in the data simply never arrive, so the app meets real gaps.
- **EvaluateFn**
  - Loads every SCHED item once per container (a few hundred items).
  - Then, for each active journey: build inputs → predict → p_miss → policy → conditional write, plus a NOTIFY item in the same transaction when emailing.
- **NotifyFn**
  - Claims the item (PENDING → SENDING, or SENDING older than 60 s), publishes to SNS with attribute `user_id`, then marks it SENT.
  - 2 retries, then the dead-letter queue `fogmode-dlq`.

**Message example:**
> "Fog Mode: your 18:40 change at Kanpur Central is at risk (68% chance of missing). Train 12xxx is expected ~55 min late (range 30–95). Plan B: train 12yyy departs 20:15, 91% catchable."

### 7.6 Backtest (`eval/backtest.py`, same core code)

- **Journeys:** every pair of scope trains on a validation or test date that meets all of these:
  - leg 1 arrives at CNB and leg 2 departs CNB, and they are different trains;
  - scheduled slack between 15 and 120 min (narrower than the 15 min – 6 h the API accepts, to keep the backtest to realistic changes);
  - leg 2's next stop after CNB differs from leg 1's, so changing trains makes sense;
  - both delays at CNB are present, so the outcome is known.
- **Replay:** every 5 minutes from 6 h before leg 1's scheduled CNB arrival until the journey ends.

| Metric | Target |
|---|---|
| Missed connections alerted (AT_RISK) ≥ 30 min before A | Maximise |
| Made connections that got AT_RISK (false alarms) | ≤ 15% |
| Emails per journey | Average ≤ 1.5 |
| Plan B actually catchable | ≥ 90% |
| p_miss calibration error (10 bins) | ≤ 0.05 |

- θ_alert is picked on validation: the option with the most missed connections alerted while keeping false alarms ≤ 15%. It is written to `config/params.json`.
- The test backtest runs once.

---

## 8. Repo layout

```
config/    params.json  holidays.csv  station_renames.csv
data/      raw/  processed/                (git-ignored)
fogmode/   features.py  quantiles.py  risk.py  policy.py  model.py (tree walker)  store.py
pipeline/  check_raw.py  prepare.py  fetch_weather.py  build_rows.py
train/     baselines.py  train_models.py  export.py
eval/      evaluate.py  backtest.py  pick_demo.py
functions/ journey_api/  ingest/  evaluate/  notify/
scripts/   load_tables.py  build_replay.py  replay_fast.py  fogmode_cli.py
model/     delay_q10.json  delay_q50.json  delay_q90.json  meta.json  b1.json
reports/   data_card.md  eda.md  model_report.md  backtest_report.md
tests/     test_data.py  test_leakage.py  test_quantiles.py  test_policy.py  test_parity.py  test_handlers.py
frontend/  one-page web app (Vite + React): register a journey, watch p_miss live (docs/team/member4.md)
docs/      DATA_VALIDATION.md, team/ (member1-4.md and the contracts between them)
template.yaml  README.md
```

`config/params.json` holds every number:

```json
{
  "scope": { "hub": "CNB", "window_km": 500, "min_train_dates": 200, "train_no_first_digits": ["1", "2"], "min_run_coverage": 0.5 },
  "clean": { "delay_min": -120, "delay_max": 1440 },
  "split": { "train": ["2025-02-08", "2025-12-31"], "val": ["2026-01-01", "2026-01-18"], "test": ["2026-01-19", "2026-02-07"] },
  "features": { "recent_from_days": 10, "recent_to_days": 4, "holiday_window_days": 2, "extra_targets_per_obs": 2 },
  "fog_proxy": { "rh_min": 95, "wind_max_kmh": 10, "spread_max_c": 1, "temp_max_c": 20, "precip_max_mm": 0 },
  "model": { "quantiles": [0.1, 0.5, 0.9], "num_leaves": 63, "learning_rate": 0.05, "min_data_in_leaf": 200, "feature_fraction": 0.9, "max_trees": 2000, "early_stop": 100, "lgbm_min_gain_vs_baseline": 0.10, "weather_min_gain_on_fog": 0.05 },
  "risk": { "min_transfer_min": 15, "min_dwell_min": 2, "mc_samples": 2000 },
  "policy": { "theta_alert": 0.50, "theta_alert_grid": [0.40, 0.50, 0.60], "theta_clear": 0.20, "debounce_ticks": 2, "cooldown_min": 30, "plan_b_min_p_make": 0.80, "plan_b_window_h": 6, "expire_after_h": 6 },
  "replay": { "advance_min": 5 }
}
```

---

## 9. Implementation phases

The research, source choice and feasibility phases from the earlier roadmap are finished; this document is their output. Each phase below lists what it produces and how to check it is done.

### Phase 1: Setup and download · **done (18 Dec 2026)**
- D1 and D3 are in `data/raw/`; `config/holidays.csv` and `config/station_renames.csv` are written.
- `pipeline/check_raw.py` converts `combined_delay.csv` to `data/interim/delay.parquet` (streaming, ~20 s) and re-runs every Section 2 check. All pass and match the numbers in Section 2.

### Phase 2: Data preparation · **done (18 Dec 2026)**
- `pipeline/prepare.py` (Section 4, steps 1–6 and 8–10, ~2 min) and `pipeline/fetch_weather.py` (step 7; cached per cell, safe to restart).
- **Output:** `data/processed/stops.parquet`, `stations.parquet`, `weather_hourly.parquet`, and `reports/data_card.md` with every count and drop.
- `tests/test_data.py` passes.

### Phase 3: Exploratory analysis (~3 h) · needs 2
These questions are answered in `reports/eda.md`:
1. How is delay spread at CNB, by month and by `type_code`?
2. How does Δ grow with `stops_ahead`?
3. Do trains recover time near their final stop?
4. On fog-proxy days, are delays higher than on clear days (December only, so the result says nothing about the test period)?
5. Do missing reports cluster by station?
6. How much does delay vary by hour of day?

- **Done when:** each question has a chart and a one-line answer.
- Nothing in the plan changes based on these results except the report text.

### Phase 4: Training rows · **done (18 Dec 2026)**
- `pipeline/build_rows.py` (Sections 5.1–5.3: V1, V2 and every extra input group, ~40 s). 1,055,393 rows: train 945,805 / validation 51,662 / test 57,926.
- **Output:** `data/processed/rows_{train,val,test}.parquet`; counts in `reports/data_card.md`.
- `tests/test_leakage.py` passes: labels after `as_of`, inputs at or before it, `recent_delay_j` recomputed on a sample, no date in two splits, and a deterministic rebuild even from shuffled input.

### Phase 5: Models and evaluation (~5 h) · needs 4
- Rows already contain every candidate input (`FEATURES_ALL`); `fogmode/features.py` lists the groups and the starting `FEATURES_V3`.
- **Tasks:**
  - B0, B1, Ridge, LGBM-V1, LGBM-V2;
  - apply the gates (Section 6.3);
  - run the test set once;
  - export (Section 6.4).
- **Output:** `model/*.json` and `reports/model_report.md`.
- **Done when:** the parity test passes and the report shows every Section 6.2 metric and breakdown.

### Phase 6: Core logic and backtest (~4 h) · needs 5
- **Tasks:**
  - `quantiles.py` (sampling, including the "not arrived yet" rule), `risk.py`, `policy.py`, plan B;
  - `fogmode/features.py::build_features`, the one-row version used by EvaluateFn. **A parity test checks it against `build_rows.py` on 1,000 validation rows.** Without it, the features at serving time can silently drift from the ones the model was trained on;
  - `backtest.py` on validation (choose θ_alert), then test once.
- **Output:** `reports/backtest_report.md` and the final `params.json`.
- **Done when** the policy tests show:
  - a single bad tick sends nothing;
  - MISSED is sent at once;
  - RECOVERED needs 2 calm ticks;
  - the cooldown holds;
  - identical inputs give an identical p_miss.

### Phase 7: AWS app (~6 h) · needs 6
- **Tasks:**
  - install the AWS SAM CLI;
  - `template.yaml` (table, index, stream, TTL, bus, rule, scheduler, S3 bucket for the replay files, 4 functions, SNS topic, dead-letter queue);
  - `scripts/load_tables.py` and `build_replay.py` (test-period events for **all** stops of scope trains, plus the window-station reports of the other trains if the network or regime groups ship, to S3, one file per date. Pre-load the 10 days before the replay start, for `last3_*`);
  - the 4 handlers and the CLI.
- **Output:** a deployed stack.
- **Done when:**
  - `sam validate --lint` and `sam deploy` succeed;
  - a registered journey gets the SNS confirmation email;
  - sending the same tick twice changes nothing;
  - one NOTIFY item produces exactly one email;
  - removing `sns:Publish` sends the message to `fogmode-dlq`.

### Phase 8: Demo, tests, documentation (~3 h) · needs 7
- **Tasks:**
  - `eval/pick_demo.py` picks, from the test backtest, the first journey (by date) of each kind:
    - S1 connected with no email;
    - S2 AT_RISK then RECOVERED;
    - S3 AT_RISK then MISSED with plan B.
  - `replay_fast.py --assert` checks that each scenario's email sequence matches.
  - README covering setup, data sources and licences, results, and limitations.
- **Done when:** all 3 scenarios pass twice in a row and the README has the test-set results.

**Total:** about 30 hours for one person. With two people: person A takes Phases 1–5, person B takes Phase 7, starting from the item layout in Section 7.4, and they share Phase 6.

---

## 10. Known limitations (stated in the README)

1. **Data provenance.** D1 is scraped from etrain.info, a copy of NTES. NTES relies partly on manual reporting by station staff. The dataset has no stated licence.
2. **No live mode.** The app replays recorded data. A live version would need licensed NTES or CRIS access.
3. **One year, one region.** The test period is winter only, so summer and monsoon accuracy is not measured on held-out data.
4. **Fog is a proxy.** Grid cells are about 25 km, and real fog is very local.
5. **Data gaps.** About 4.9% of station reports are missing. There are no intermediate departure times (hence the 2-minute rule) and no cancellation flag (hence the "not run" rule).
6. **Fixed 15-minute transfer.** There is no public data on transfer times at CNB.
7. **Hidden causes.** Freight traffic, maintenance blocks, accidents and protests are not in any dataset, so some large delays can't be predicted.
8. **One timetable copy.** `combined_schedule.csv` is a single copy of the timetable. Stop lists didn't change during the year (checked), but if a train's scheduled *times* were revised mid-year, its event times for earlier dates are off by that revision. The 96.5% of runs with perfect time order suggests this is rare, but it can't be ruled out.
9. **Stale reports.** The model is trained at the moment a station reports. Between reports, the app reuses the last report as if it were fresh. The "not arrived yet" rule (Section 7.1) stops the worst error: a silent, overdue train looking safe. The backtest shows results by minutes since the last report.

## 11. What changed from the previous (Netherlands) design

| Previous | Now |
|---|---|
| Dutch GTFS-RT live feed, polled every minute | Replay of recorded Indian data, one tick = 5 simulated min |
| Delays in seconds, minute-by-minute snapshots | Delays in minutes, one report per station passed |
| Feed health, silence ratio, report-age inputs | Removed: the data has no report timestamps, only station passing times. Missing reports are still replayed as real gaps |
| Transfer time drawn at random, with profiles | Fixed 15 min |
| Five quantiles | Three quantiles (0.1 / 0.5 / 0.9) |
| Simulator for training | No simulated data anywhere |
| EventBridge Pipe for the outbox | DynamoDB stream triggers NotifyFn directly |
| ROUTE index items | Schedules cached in Lambda memory (a few hundred trains) |
| SMS and email | Email only |
| Weather as an optional add-on | Weather (V2) tested against no weather (V1), with a fixed rule to keep it |

**Unchanged:**
- predicting the change from the current delay, with a range;
- the strict `as_of` rule;
- baselines before ML, with fixed gates;
- the date-based split;
- the LightGBM → JSON → tree-walker export;
- the transactional outbox;
- the conditional, repeat-safe writes.

**Sources:**
- [Kaggle: Indian Railways - Delay Dataset](https://www.kaggle.com/datasets/rxydenxd/indian-railways-delay-dataset)
- [uplakshya07/indian_railway_delay](https://github.com/uplakshya07/indian_railway_delay)
- [riya34-k/Indian-Railways-Train-Delay-Analysis-SQL-](https://github.com/riya34-k/Indian-Railways-Train-Delay-Analysis-SQL-)
- [Open-Meteo Historical Weather API](https://open-meteo.com/en/docs/historical-weather-api)
- [datameet/railways](https://github.com/datameet/railways)
- [Kaggle: Indian Railway Delay Dataset (simulated, not used)](https://www.kaggle.com/datasets/vishwassrivastava1/indian-railway-delay-dataset)

---

## 12. Implementation review (18 Dec 2026)

Phases 1, 2 and 4 were built against this design, on the full Kaggle download. Each finding below is either a change to the design (already made in the sections named) or a confirmation that the design holds.

### Changes made

| # | Finding (measured) | Change | Where |
|---|---|---|---|
| R1 | `combined_delay` keeps the old codes `JAIS`, `KCJ`, `FTG` all year. Without a mapping, 3 of the 247 window stations had no data at all | Map old → new codes before alignment, only for old codes the schedule never uses. Window stations 244 → 247; alignment drops 3.56% → 3.39% | §2 D1, §4 step 3 |
| R2 | No "not arrived yet" rule in the risk sampling: a silent, overdue train could look safe | Samples for a train that hasn't reached CNB are raised to the current replay time + 1 min | §7.1 |
| R3 | Training rows exist only at report times, so the model never sees a stale report | Kept as is (the data has no report timestamps); R2 handles the risk side; backtest broken down by minutes since the last report | §5.2, §10 item 9 |
| R4 | Validation (18 dates) and test (20 dates) are short, and peak-fog days swing results | Bootstrap 95% intervals over dates; gates need the interval of the gain to stay above 0 | §6.2, §6.3 |
| R5 | `delay_trend` at the first window stop needs the stop before the window | `stops.parquet` keeps every stop of a scope train (`in_window` flag), and the replay ingests all stops, not only window stops | §4 step 10, §5.2, Phase 7 |
| R6 | "No value computed using validation or test dates" contradicted `recent_delay_j`, which uses the previous days | Clarified: past observations are allowed (a live system has them); only *fitted* values must not touch validation or test data | §4 step 9, §5.2 |
| R7 | 39 (i, j) pairs have identical event times, so their label isn't strictly after `as_of` | Dropped | §5.1 |
| R8 | The order rule didn't say which stop of an out-of-order pair to empty | Empty whichever one leaves the run in order; otherwise exclude the run | §4 checks |
| R9 | The serving feature code (`build_features`) and the training code (`build_rows.py`) are separate, so they can drift apart | Phase 6 adds a parity test between them | §9 Phase 6 |
| R10 | Loading the 1 GB CSV takes more memory than is free on a typical laptop | `check_raw.py` converts it once to `data/interim/delay.parquet` by streaming; later steps read only the scope trains | §4 step 10 |
| R12 | 76 runs end with a delay jump of over 300 min that nothing after it confirms (e.g. +1,314 min in a 37-min section). Large jumps elsewhere persist into the next stop, so those stay | Empty such last reported delays (`clean.last_stop_jump_max` = 300) | §4 step 4 |
| R13 | Weather ended on the last test date, so 1,473 test rows from runs still running on 8–9 Feb had none | Fetch 3 days past the test end | §2 D2 |
| R11 | §2 said RSTGCN is not publicly released | Corrected (it is public, but not needed) | §2 "Not used" |

| R14 | Requested: use as much of the data as possible. Added 7 input groups (26 inputs) from the same four datasets, each leak-free and computable live (§5.3) | Built into the rows; chosen by the group gate | §5.3, §6.1, §6.3 |
| R15 | The d−10 … d−4 history lags the fog regime by about a week and looks harmful on the January window | Added `last3_*` (the last runs that had passed j before `as_of`): the biggest single gain in the preview | §5.3, §6.5 |
| R16 | Choosing inputs on the 1–18 Jan window alone gives the wrong answer (fog easing there) | Inputs chosen on 3 rolling fog-season folds with a 4-day gap | §6.3 |
| R17 | Weather (V2) is worse than V1 across all 3 folds in the preview | Kept as a candidate so the formal gate decides, but expect "weather did not help". The network and regime inputs carry the fog effect | §6.5 |
| R18 | A float32 running sum over ~3M reports gave wrong window means (4.0 instead of 3.5); the brute-force leakage test caught it | Sums in float64 | `build_rows.py` |

### Confirmed as designed

- **Every Section 2 number reproduces exactly:** 38,428,703 rows, 4.88% empty, 15,073 out of range, 272 duplicate train numbers, 436 trains at CNB, 0 missing days, `date` = journey start date (100% of 491,256 multi-day groups), 322 candidates, 92 scope trains, 1,364 window train-stops.
- **Fog proxy:** the same counts at Kanpur from two Open-Meteo endpoints. **Visibility was tested as an alternative and rejected** (§2 D2).
- **Medians at CNB by split:** 16 / 33 / 17 min (train / validation / test), as in §2.

### Skeleton: what stays and what goes

| Item | Decision |
|---|---|
| `pipeline/`, `fogmode/`, `train/`, `eval/`, `functions/`, `scripts/`, `tests/`, `template.yaml` | **Keep.** They match §8, one stub per planned piece |
| `fogmode/features.py::build_features` | **Keep, implement in Phase 6** with the R9 parity test. Training rows don't use it |
| Leftover `dataset/` and `sim/` folders (only `__pycache__` from the old version) | Removed |
| `requirements.txt` | **Keep as is:** every package is used (scikit-learn for Ridge, requests for weather, pytest for tests) |
| `reports/data_card.md` | **Commit it:** it holds only counts, no raw data |
| Old-version data in `data/raw/` and `data/processed/` (`pjay_daily`, `rstgcn`, `feed_steps*.jsonl`, `journeys.*`, `actuals.parquet`, `train_delay_weather_16stations.*`, ~325 MB) | Not used by anything now. Safe to delete locally (git-ignored, never committed) |
| Earlier suggestion to reuse code from commit `0f67bc5` | Still useful as a reference for the tree walker, the outbox claim logic and the DLQ policies in the template, but the data shapes differ, so copy ideas, not files |
