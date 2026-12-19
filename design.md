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
| Weather data | Open-Meteo Historical Forecast API (hourly, free, no key), including real visibility. Fog = visibility < 1 km |
| Station coordinates | datameet/railways `stations.json` |
| Holidays | DoPT (Government of India) gazetted holiday lists for 2025 and 2026, typed into `config/holidays.csv` |
| Hub station | Kanpur Central, code `CNB` |
| Trains in scope | Train numbers starting with 1 or 2 (long-distance Mail/Express/Superfast) that stop at CNB and have at least 200 journey dates in the training period |
| Stations in scope | On each of those trains, the stops within 500 km of CNB along its route (by `distance_from_origin`) |
| What is predicted | Δ = delay at a later station j − delay at the current station i (minutes) |
| Model | LightGBM quantile regression (0.1 / 0.5 / 0.9), compared with 2 baselines and Ridge |
| Split | By journey date. Train: 2025-02-08 … 2025-12-31. Validation: 2026-01-01 … 2026-01-18. Test: 2026-01-19 … 2026-02-07 |
| Patchy updates (the brief's "hard part") | Two model inputs learned from real gaps in the data: minutes since the train's last report, and minutes it is overdue at its next stop |
| Transfer time at CNB (the brief's "variable platform-change time") | A range, not a fixed number: lognormal, median 8 min, 90th percentile 15 min, scaled by passenger profile. This is a stated assumption, because no transfer-time data exists |
| App data | Replay of the test period |
| Platform | **AWS only.** Every running part of the project is an AWS service: Lambda, DynamoDB, S3, EventBridge (bus, rule, Scheduler), SNS, SQS, Cognito identity pool, CloudWatch, CloudFront, CloudFormation via AWS SAM. No other hosting, auth, email or database service |
| Alerts | Email through Amazon SNS (no SMS) |
| Deployment | AWS SAM (one stack), Python 3.13 Lambdas, region ap-south-1 |
| Frontend | Static single-page app in a private S3 bucket behind CloudFront (same SAM stack). The browser gets guest credentials from the Cognito identity pool and signs API calls with the **AWS SDK for JavaScript v3**. No third-party hosting or auth |
| Data storage | Raw inputs and the processed tables are kept in a private S3 bucket (`data/` stays out of git). The external data sources below are read **once, offline**, to build the dataset; the running app never calls them |
| Offline build tools | Python 3.13, pandas, pyarrow, scikit-learn, lightgbm, requests, matplotlib, pytest (open-source libraries run on a developer machine or Amazon SageMaker; not services) |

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

### D2. Weather: Open-Meteo Historical Forecast API

- **Endpoint:** `https://historical-forecast-api.open-meteo.com/v1/forecast`
- **Hourly variables:** `visibility, weather_code, temperature_2m, relative_humidity_2m, dew_point_2m, precipitation, wind_speed_10m`
- **Settings:** `timezone=GMT`, so hours are stored in UTC. Dates 2025-02-01 … 2026-02-10:
  - starting a week before the delay data, so the 12-hour look-backs have history from day one;
  - ending 3 days after the last journey date, because trains leaving on 7 Feb arrive on 8–9 Feb.
- **What it is:** Open-Meteo's archive of its own weather-model forecasts, stitched together from the first hours of each model run.
  - Each value is what was being forecast for that hour at that time, so it would have been available in real time. That fits the "known at `as_of`" rule.
  - It is model output, not a measurement at a weather station.
- **Licence:** CC BY 4.0 (attribution in the README); the free tier is for non-commercial use.
- **Coverage:** one request per weather cell. Each station is put in the cell given by rounding its lat/lon to the nearest 0.25°.
- **Rate limits:** the free API allows 10,000 call-equivalents per day, and a one-year request counts as several. `pipeline/fetch_weather.py` pauses 2 s between cells and caches each cell to `data/raw/weather/<cell>.parquet`, so a re-run never fetches twice.

**Fog definition:**
- **fog = visibility < 1,000 m.**
- **Visibility is capped at 5,000 m** before use. Until Oct 2025 the forecast model reports its 24,140 m ceiling for 76–99.7% of hours; from Oct 2025 the values vary normally (median 10–15 km). Without the cap, the model would learn "before vs after October" instead of fog. Fog and severity are unaffected by the cap.
- `fog_severity`: 0 = 1,000 m or more · 1 = 500–999 m · 2 = 200–499 m · 3 = under 200 m.

**Tested on 18 Dec 2026** at Kanpur, for the full year: 8,760 hours, with no gaps in any variable.

| Period | Hours with visibility < 1 km |
|---|---|
| Feb–Oct 2025 | 0 |
| Nov 2025 | 3 |
| Dec 2025 | 86 |
| Jan 2026 | 75 |
| 1–7 Feb 2026 | 11 |

**Why this endpoint and not the reanalysis archive (`archive-api`), which was tested first:**
- The archive has no visibility and never reports fog codes 45/48.
- A fog rule built from its humidity, wind and temperature caught 95% of the real low-visibility hours, but nearly half of its "fog" hours had visibility above 1 km.
- The teammate dataset (see "Not used") took its visibility from this same API; its values match exactly on 724 Kanpur hours.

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
| RSTGCN and Gaurav–Srivastava research data | Not publicly released |
| data.gov.in timetable | Download missing; the copy is from 2015 |
| Kaggle "Indian Railway Delay Dataset" (vishwassrivastava1) | **Simulated** by its author, so not real data |
| etrain.info / runningstatus.in average-delay pages | Averages, not per-run records |
| IMD station data | Paid and slow |
| Maintenance blocks, signal failures, accidents, freight traffic | No structured public data. Listed as a limitation |
| Train coach-sharing (inbound rake) links | No reliable public source |
| Teammate's processed dataset (`processed-*.zip`: 16 stations, 30 Oct 2025 – 7 Feb 2026) | Checked 18 Dec 2026. Its delays *are* the Kaggle delays for a subset: all 65,210 overlapping rows are identical. Its platforms, transfer times and patchy feed are synthetic. Its weather is matched to the scheduled arrival hour, which leaks future weather into upstream predictions. **Its visibility source was adopted** (D2) |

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
3. **Renamed stations in the delay file, then alignment.**
   - Some delay rows use a station's pre-rename code (`JAIS`, `KCJ`, `FTG`) while the timetable uses the new one (`GUGD`, `JAIC`, `THWM`).
   - Such a row's code is mapped old → new via `config/station_renames.csv`, **per train**: only when that train's own timetable lists the new code and not the old one. 2 trains still list the old codes themselves and are left alone.
   - 2,503 rows were mapped; without this, 3 window stations had no reports at all.
   - **Then align delay rows to the schedule**, matching on (`train_no`, `station_no`):
   - if `station_name` matches, keep the row;
   - otherwise, if that `station_name` appears exactly once in the train's schedule, take that stop's `station_no`;
   - otherwise drop the row.
   - All three outcomes are counted in the data card.
4. **Clean delays.**
   - Values outside [−120, 1440] become empty.
   - Duplicate (journey_date, `train_no`, `station_no`) rows: keep the first and count the rest.
5. **Event time and two source-error rules:**
   - **Placeholder zeros:** a block of consecutive exactly-0 delays is set to empty when the report before it is ≥ 30 min late *and* the report after it is ≥ 15 min late.
     - Example from the data: 115 min late at Kanpur, then exactly 0 at 8 stations, then 26 min late.
     - Found 18 Dec 2026: 1,796 cases of late (≥ 30) → exactly 0. In 1 of 4 the train is late again right after, so those zeros are scraping placeholders. The other 3 in 4 stay near on time afterwards (median 6 min), consistent with timetable slack, so they are kept as real recoveries.
   - **Unconfirmed last-stop spikes:** a run's last reported delay that is more than 300 min above the previous report is set to empty. Example: 9–32 min late all the way, then 1,323 min at the last stop. 84 cases. Big jumps mid-route are kept, because the next report confirms or refutes them.
   - `event_ts = scheduled time + delay`. This is when the train passed that stop, and it becomes the prediction time (`as_of`) for rows observed there.
   - **Order rule:** a stop is out of order if its `event_ts` is earlier than the **latest** earlier event in the run, not just the previous stop's. If exactly 1 stop is out of order, its delay is set to empty; if more than 1 are, the run is excluded.
6. **Coordinates and cells:** D3 coordinates, gap-filling as described, then `cell_id` = lat/lon rounded to 0.25°.
7. **Weather:**
   - Fetch D2 for each unique cell.
   - Compute `fog` (visibility < 1,000 m) and `fog_severity` per hour.
   - Compute `precip_3h` (sum of the current and previous 2 hours) and `fog_hours_12h` (fog hours in the current and previous 11 hours).
   - Attach to each stop the weather at its cell for the hour its event happened (`event_ts` rounded down to the hour). That is the observation station's weather at the moment of the report, so it is known at `as_of`.
8. **Holidays:** `holiday_window` per journey date, from D4.
9. **Recent history** (`recent_delay_j`): the mean delay of this train at stop j over journey dates d−10 … d−4.
   - d−4 is the latest date used, so even a 3-day run from an earlier date has finished before the current run.
   - Left empty if there are fewer than 2 values.
10. **Outputs:**
    - `data/processed/stops.parquet`: one row per run and window stop, combining:
      - schedule;
      - delay;
      - event time;
      - train type;
      - holiday window;
      - recent history;
      - station coordinates and cell;
      - the weather at that stop in the event hour;
    - `weather_hourly.parquet`;
    - `stations.parquet`;
    - `reports/data_card.md`: sources, licences, counts, everything dropped and why, and the Phase 1 check results.

**Automatic checks** (`tests/test_data.py`):
- no delay outside [−120, 1440];
- event times increase along each run (the order rule in step 5);
- no placeholder zeros remain (step 5);
- every reported stop has weather;
- every stop has a `cell_id`;
- no run appears in two splits.

---

## 5. Prediction problem

### 5.1 Rows and label
- **Base unit:** (run, observed stop i, target stop j), with i before j, both inside the window, and both delays valid.
- **Targets for each i:**
  - CNB, if CNB is after i (the app's key prediction);
  - plus 2 other later stops, picked at random with a seed = first 8 bytes of sha256(`"<train_no>|<journey_date>|<i>"`), so every horizon is covered and rebuilds give the same rows. Python's built-in `hash()` must not be used: it changes on every run.
- **Prediction times (`as_of`) per base unit**, which is how the model learns what silence means (the brief's patchy updates):
  - `as_of` = `event_ts` at i + k × 15 min, for k = 0, 1, 2, …;
  - while `as_of` is before the run's next valid report and within 3 h of `event_ts` at i.
  - These gaps are real: stops with no report in the data become longer silences, exactly as the app will meet them in the replay.
- **Label:** Δ = delay_j − delay_i, in minutes. Label time (`event_ts` at j) is always after `as_of`.
- **Predicted delay at j** = delay_i + predicted Δ.

### 5.2 Inputs

Every input is known at `as_of`.

**FEATURES_V1 (no weather):**

| # | Input | Definition | Known when |
|---|---|---|---|
| 1 | `delay_i` | Delay at the last reported stop i (min) | At `as_of` |
| 2 | `is_origin_obs` | 1 if i is the origin (departure delay) | Timetable |
| 3 | `delay_trend` | delay_i − delay at the previous stop with a valid delay (empty if none) | Before `as_of` |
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
| 14 | `mins_since_report` | `as_of` − `event_ts` at i | At `as_of` |
| 15 | `overdue_min` | max(0, `as_of` − (scheduled time at the stop after i + delay_i)): how late the next report is against what the current delay implies | At `as_of` |
| 16 | `network_delay_60m` | Mean delay of reports from **other** scope runs with `event_ts` in (`as_of` − 60 min, `as_of`]. Shows congestion and widespread disruption right now. Empty if none | At `as_of` |
| 17 | `sched_load_j` | Number of scope-train runs on that date scheduled at station j within ±60 min of this train's scheduled time there. Shows how busy the station is | Timetable |

**FEATURES_V2 = V1 + weather.** Each value is from its cell's hour containing `as_of`, or earlier hours.

| # | Input | Definition |
|---|---|---|
| 18 | `vis_i` | Visibility (m) at i's cell |
| 19 | `fog_hours_12h_i` | Fog hours (visibility < 1 km) over the last 12 h at i's cell |
| 20 | `min_vis_ahead` | Lowest visibility at the `as_of` hour across the cells of the stops after i up to and including j: fog on the stretch still to run, as forecast now |
| 21 | `temp_i` | Temperature at i's cell |
| 22 | `rh_i` | Relative humidity at i's cell |
| 23 | `wind_i` | Wind speed at i's cell |
| 24 | `precip_3h_i` | Rain over the last 3 h at i's cell (monsoon) |

**Considered and left out:**

| Factor | Why |
|---|---|
| Platform numbers, transfer times | No real data (the teammate's are synthetic) |
| Number of platforms per station | Known only for 16 stations |
| Pressure, cloud cover, wind gusts and direction, apparent temperature | No clear link to delay beyond the inputs kept; adding them would only make the model look advanced |
| `month`, day of year | The test months never appear in training; season is carried by weather |
| Anything measured at or after j | Its delay, or its weather when the train arrives |
| Averages over the whole run, or values computed using validation or test dates | Leakage |

**The leakage test** (`tests/test_leakage.py`) checks:
- every input's source time ≤ `as_of`, including weather hours and the reports behind `network_delay_60m`;
- every label time > `as_of`;
- `recent_delay_j` uses only dates ≤ d−4;
- no journey date appears in two splits.

**Note on forecast weather.** Each D2 value is the forecast for that hour made shortly before it. A live system would read the same kind of value at the same moment, so using it is not looking ahead.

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

**LightGBM settings:**
- objective `quantile`, α ∈ {0.1, 0.5, 0.9}, one model each;
- `num_leaves` 63, `learning_rate` 0.05, `min_data_in_leaf` 200, `feature_fraction` 0.9;
- up to 2,000 trees, with early stopping after 100 rounds without improvement on validation;
- `type_code` as a categorical input;
- no monotone constraints: LightGBM does not allow them with the quantile objective (found when training). Instead, the model report checks on test that the median predicted change does not go down as `overdue_min` grows;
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
| Breakdowns | `stops_ahead` bucket, `type_code`, fog at i (`vis_i` < 1 km) yes/no, `mins_since_report` bucket (0 / 1–30 / 31–60 / 60+), the 10 busiest target stations, each test week |

### 6.3 Gates (fixed in advance)

Only two kinds of model can ship, because the app needs a range: a LightGBM model or B1. B0 and Ridge are reported for comparison only.

1. **Weather check first.** Fog is central to this project, so weather stays in by default.
   - LGBM-V2 (with weather) is used unless, on validation, it is **worse** than V1, either overall or on rows with `fog_hours_12h_i` > 0. The winner is called LGBM*.
   - The report always states how much weather changed the error on fog rows and on clear rows, whichever version wins.
2. **ML check:** LGBM* ships only if its validation MAE is **at least 10% lower** than the better of B0 and B1. Otherwise B1 ships.
3. **The test set is evaluated once**, after both choices are frozen. Results go in `reports/model_report.md` whether they are good or bad.

### 6.4 Export for Lambda
- `booster.dump_model()` is saved to `model/delay_q{10,50,90}.json`, plus `model/meta.json` holding:
  - the feature list and version;
  - the `type_code` category list;
  - each feature's training min/max;
  - the chosen model name.
- A ~30-line pure-Python tree walker evaluates the dumps, so Lambda needs no ML library.
- **Parity test:** walker vs `booster.predict` agree within 1e-6 on 1,000 validation rows.
- **Out-of-range rule:** if any input is outside its training min/max, that prediction falls back to B1.
- **Interval calibration:** `train/export.py` also stores `interval_widen_min` in `meta.json`: the minutes added below q10 and above q90 so that the range covers 80% of validation rows (split conformal; fitted on validation only, the median is unchanged). `fogmode.model` and the backtest both apply it.
- **B1 for Lambda:** `train/export.py` also writes `model/b1.json`. It holds B1's quantiles for every (train, i, CNB) pair plus the two fallback tables. It is bundled with EvaluateFn, which only ever predicts delay at CNB.

### 6.5 Model comparison (Phase 5b)

After the gates pick the feature set, four model families are compared on **the same inputs, rows, early stopping and metrics** (`train/compare_models.py`, `reports/model_comparison.md`):

| Model | Range (q10 / q90)? | Settings, matched to LightGBM where possible |
|---|---|---|
| LightGBM | yes: quantile loss | Section 6.1 |
| XGBoost | yes: `reg:quantileerror` | hist, lossguide, 63 leaves, learning rate 0.05, `min_child_weight` 200, column sample 0.9, early stopping 100 |
| CatBoost | yes: `Quantile:alpha` | depth 6 (64 leaves), learning rate 0.05, early stopping 100, `type_code` as a native category |
| Random Forest | no: no quantile loss | 100 trees, `min_samples_leaf` 200, 10% of rows per tree; **compared on its point prediction only, cannot ship** |

- **The winner** is the model with a range that has the lowest validation MAE, but XGBoost or CatBoost replaces LightGBM only if its validation MAE is **at least 1% lower** (`challenger_min_gain`; smaller gaps are noise, and LightGBM already has the Lambda walker and parity test). The winner must still pass gate 2 (at least 10% better than the better baseline).
- **Result (18 Dec 2026):** validation MAE LightGBM 36.81, XGBoost 36.78 (0.1% lower), CatBoost 37.03, Random Forest 42.91. No challenger clears 1%, so **LightGBM-V2 ships**. The 1% rule was added after seeing this near-tie; the report says so.
- The choice uses validation only. Test numbers are reported for every model, for information.
- If XGBoost or CatBoost wins, an exporter and walker for its tree format are added to Section 6.4, under the same 1e-6 parity test.

---

## 7. The Fog Mode app

### 7.1 Connection logic (`fogmode/risk.py`)

For a journey: leg 1 train arrives at CNB, then leg 2 train departs CNB.

- **A** (leg 1 arrival at CNB) = scheduled arrival + leg 1's delay at CNB.
- **D** (leg 2 departure from CNB):
  - CNB is leg 2's origin: D = scheduled departure + max(0, departure delay).
  - Otherwise: D = max(scheduled departure, scheduled arrival + arrival delay + 2 min). This 2-minute minimum stop is needed because the data has no departure times at intermediate stops.
- **T** (the passenger's transfer time at CNB), the brief's "variable platform-change time". No data on this exists anywhere, so it is a **stated assumption**:
  - T is lognormal with median 8 min × profile multiplier and log-σ 0.49 (so the 90th percentile is 15 min for STANDARD), clipped to [2, 60] min;
  - profile multipliers: FAST 0.8, STANDARD 1.0, STEP_FREE 1.5 (luggage, children, lifts);
  - the passenger picks their profile when registering.
- The connection is **made** when A + T ≤ D. The backtest truth uses the same rule with one T drawn per journey (Section 7.6), so the predictions and the truth they are scored against use one definition.

**Delay distribution at CNB for a train:**

1. **Delay at CNB already reported:** that value, with no uncertainty.
2. **Passed CNB with no report** (a later stop reported, CNB empty): the delay at the first later reported stop.
3. **Latest report at a stop i before CNB and inside the window:** the shipped model's q10/q50/q90 of Δ, added to delay_i. The inputs are computed at the current replay time, so `mins_since_report` and `overdue_min` grow while the train stays silent.
4. **No report yet, or the latest report is outside the window:** prior quantiles, i.e. the train's q10/q50/q90 delay at CNB on the training dates (at least 10 values, otherwise its `type_code` group's).

**p_miss**:
- Draw N = 2,000 samples per train from a fixed lattice instead of random numbers (`fogmode/quantiles.py`): point k gets u = (k + 0.5)/N for A, ((769k) mod N + 0.5)/N for D, and ((1471k) mod N + 0.5)/N for T. That makes it deterministic with no seeds (the same inputs always give the same p_miss), spreads the points evenly, and gives the app and the backtest identical samples.
- Sampling is a straight-line interpolation through the points:
  - u = 0 → q10 − (q50 − q10)
  - u = 0.1 → q10
  - u = 0.5 → q50
  - u = 0.9 → q90
  - u = 1 → q90 + 2(q90 − q50) (heavier late tail)
- Each delay sample is clipped to [−120, 1440].
- **Not there yet:** a train with no report at or past CNB cannot already be there, so its arrival or departure samples are raised to at least the current replay time. This is what makes "leg 2 has left and leg 1 isn't at CNB yet" a certain miss.
- p_miss = share of samples where A + T > D. A, D and T are treated as independent.

### 7.2 Alert policy (`fogmode/policy.py`)

Evaluated every tick (5 simulated minutes) for each active journey. Stored state: `OK`, `AT_RISK` or `ENDED`.

- "A known" or "D known" means case 1 or 2 of the delay list in Section 7.1: the train has reported at CNB or has passed it.
- "D known" is **not** the same as "leg 2 has left". For a train passing through, its CNB report is its *arrival*, and D is later. So "leg 2 has left" means D known **and** replay time ≥ D.

| # | Condition | Action |
|---|---|---|
| 1 | Replay time > leg 2 scheduled departure + 6 h | ENDED (EXPIRED), no message |
| 2 | Leg 2 has left and p_miss < 0.5 | ENDED (CONNECTED), no message |
| 3 | Leg 2 has left and p_miss ≥ 0.5 (this includes leg 1 not yet at CNB, where p_miss = 1), **or** p_miss ≥ 0.95 on 2 ticks in a row | Email **MISSED** with plan B, then ENDED (MISSED). No cooldown |
| 4 | State OK, p_miss ≥ θ_alert on 2 ticks in a row, cooldown over | Email **AT_RISK** (p_miss, predicted delays, plan B); state AT_RISK |
| 5 | State AT_RISK, p_miss < 0.20 on 2 ticks in a row, cooldown over | Email **RECOVERED**; state OK |
| 6 | Otherwise | No change |

- θ_alert defaults to 0.50 and is chosen from {0.40, 0.50, 0.60} by the validation backtest (Section 7.6). **Result (18 Dec 2026): 0.60.** No setting met false alarms ≤ 15% on validation (0.60 gave 15.2%), so the strictest was used. Test: 85.6% of missed connections alerted ≥ 30 min ahead, 8.2% false alarms, 0.47 emails per journey, plan B catchable 93.6% of the time.
- The 0.20 all-clear threshold stays below every θ_alert option, so the gap between them stops flip-flopping.
- Cooldown: 30 simulated minutes between AT_RISK and RECOVERED emails.

**Plan B:**
- Candidates: trains in scope that run on that date, stop at CNB and then at the journey's destination, and are scheduled to leave CNB within 6 h after leg 2.
- For each, p_make = P(A + T ≤ D_candidate), using the same leg 1 and T samples.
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

scripts/fogmode_cli.py ──SigV4──▶ JourneyApiFn (Function URL, AWS_IAM) ──▶ JOURNEY, EMAIL items + SNS subscribe
```

**Simplified from the previous design:**
- the DynamoDB stream triggers NotifyFn directly (Lambda event filter) instead of an EventBridge Pipe;
- the route index and feed-health tracking are gone;

EventBridge is still used for the Scheduler, the bus and the rule.

### 7.4 DynamoDB table `fogmode` (keys `pk` / `sk`, on demand, stream on, TTL `expires_at`)

| Item | Key | Contents | Written by |
|---|---|---|---|
| Train schedule | `TRAIN#<train_no>` / `SCHED` | `type_code`, `hub_sn`, CNB arrival/departure minutes, `prior` [q10, q50, q90], stops {`station_no`: code, name, `dist_km`, `sched_min`, `cell_id`} | `scripts/load_tables.py` |
| Run state | `RUN#<train_no>#<journey_date>` / `STATE` | Reported delays {`station_no`: [`delay`, `event_ts`]}, `last_station_no`, `recent_delay` {`station_no`: value} | Loader (recent), IngestFn (reports) |
| Weather | `WEATHER#<hour_ts>` / `CELLS` | {`cell_id`: [visibility, `fog_hours_12h`, temp, rh, wind, `precip_3h`]} for all 154 cells, so one read per tick (test period only) | Loader |
| Clock | `CLOCK` / `REPLAY` | `as_of_ts`, version, `last_tick_id` | IngestFn |
| Network | `CLOCK` / `NETWORK` | reports of the last 60 replay minutes [event_ts, delay, run, station_no], for `network_delay_60m` | IngestFn |
| Email | `EMAIL#<email_hash>` / `SUBSCRIPTION` | subscription ARN (one SNS subscription per address) | JourneyApiFn |
| Journey | `JOURNEY#<id>` / `META` | user_id, journey_date, leg 1 and leg 2 `train_no`, destination code, state, streaks, last p_miss, plan B, `last_notified_ts`, version, `last_eval_ts`, `gsi1pk`=`ACTIVE` (removed at the end), `gsi1sk`=`<journey_date>#<id>` | JourneyApiFn, EvaluateFn |
| Notification | `JOURNEY#<id>` / `NOTIFY#<nnnn>` | kind, payload, `delivery_status` (PENDING / SENDING / SENT) | EvaluateFn, NotifyFn |

- **Index `gsi1`** finds active journeys.
- **TTL** = wall clock + 3 days on JOURNEY, NOTIFY and USER items. Reference items (TRAIN, RUN, WEATHER, CLOCK) have no TTL.
- Station names live in the TRAIN items (used in emails), so there are no separate STATION items.
- **Concurrency:** no reserved concurrency (a new account's limit of 10 doesn't allow it). Two IngestFn runs can't both advance the clock (its write needs the version just read), and two EvaluateFn runs can't both write a journey (its write needs `version`).
- **Safe repeats:** every tick carries a `tick_id` (the Scheduler's execution id, or a fresh id from the CLI); a tick_id already applied is skipped. The clock update requires the version just read. Journey writes require `version` and `last_eval_ts < as_of`. So a duplicate or late tick changes nothing.

### 7.5 Lambda functions

- **JourneyApiFn**
  - `POST /journeys {email, journey_date, leg1_train_no, leg2_train_no, destination_code, transfer_profile}`. The owner (`user_id`) is a hash of the SigV4-signed principal plus the `x-fogguard-owner` header (a random key each browser makes once; required for Cognito guests, because a Function URL does not pass the Cognito identity on and all guests share one principal), never a body field; GET and DELETE return 404 for another caller's journey. `transfer_profile` is FAST, STANDARD (the default) or STEP_FREE. `journey_date` is leg 1's start date; leg 2's run is the one that leaves CNB 10 min – 6 h after leg 1's scheduled arrival (it may have started a day or two earlier).
  - Validates:
    - both trains are in scope, stop at CNB, and run on that date;
    - the destination comes after CNB on leg 2;
    - leg 2's scheduled CNB departure − leg 1's scheduled CNB arrival is between 10 min and 6 h.
  - Creates the journey with `attribute_not_exists` (a repeat request returns the same id) and subscribes the email with filter `{"email_hash": [...]}` unless that address is already subscribed (SNS allows one subscription per address, so the filter is the address, not the user).
  - Also `GET` and `DELETE /journeys/{id}`.
- **IngestFn**
  - Normal tick `{"advance_min": 5}`: advances CLOCK by `advance_min`, then reads replay events with `event_ts` in (old, new] from the date files that range touches.
  - Jump `{"set_clock": "<ISO time>"}`, used by `replay_fast.py --start`: sets CLOCK and applies all events from the previous 3 days up to that time, so trains already running have their earlier reports. Setting the clock back (a demo re-run) first removes every report after the new time.
  - In both cases it writes the events into RUN states, then publishes `TickIngested {as_of_ts}`.
  - `load_tables.py` sets the first CLOCK value to 2026-01-19 00:00 IST.
  - Missing reports in the data simply never arrive, so the app meets real gaps.
- **EvaluateFn**
  - Loads every SCHED item once per container (a few hundred items).
  - Then, for each active journey: build inputs → predict → p_miss → policy → conditional write, plus a NOTIFY item in the same transaction when emailing.
- **NotifyFn**
  - Claims the item (PENDING → SENDING, or SENDING older than 60 s), publishes to SNS with attribute `email_hash`, then marks it SENT.
  - 2 retries, then the dead-letter queue `fogmode-dlq`.

**Message example:**
> "Fog Mode: your 18:40 change at Kanpur Central is at risk (68% chance of missing). Train 12xxx is expected ~55 min late (range 30–95). Dense fog on its route: visibility 150 m near Etawah. Plan B: train 12yyy departs 20:15, 91% catchable."

- **Weather in every email:** visibility at CNB, plus the lowest visibility on leg 1's remaining route at the current replay hour (the same values as `min_vis_ahead`), from the WEATHER items.
  - Fog severity 2–3 (under 500 m) adds a "dense fog" line.
  - Clear weather shows one short line.
  - This is shown even if the shipped model is V1.

### 7.6 Backtest (`eval/backtest.py`, same core code)

- **Journeys:** every pair of scope trains on a validation or test date that meets all of these:
  - leg 1 arrives at CNB and leg 2 departs CNB, and they are different trains;
  - scheduled slack between 10 and 120 min (narrower than the 10 min – 6 h the API accepts, to keep the backtest to realistic changes);
  - leg 2's next stop after CNB differs from leg 1's, so changing trains makes sense;
  - both delays at CNB are present, so the outcome is known.
- **Passenger and true transfer time (synthetic, and reported as such):**
  - each journey gets a profile drawn from the mix 60% STANDARD / 25% FAST / 15% STEP_FREE;
  - it also gets one true transfer time T drawn from that profile's distribution (Section 7.1), with seed sha256(`"<journey_id>|truth"`), a different seed from the one p_miss uses;
  - label: made = A + T_true ≤ D, with real A and D.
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
template.yaml  README.md
```

`config/params.json` holds every number:

```json
{
  "scope": {
    "hub": "CNB",
    "window_km": 500,
    "min_train_dates": 200,
    "train_no_first_digits": [
      "1",
      "2"
    ],
    "min_run_coverage": 0.5
  },
  "clean": {
    "delay_min": -120,
    "delay_max": 1440,
    "zero_before_min": 30,
    "zero_after_min": 15,
    "last_spike_min": 300
  },
  "split": {
    "train": [
      "2025-02-08",
      "2025-12-31"
    ],
    "val": [
      "2026-01-01",
      "2026-01-18"
    ],
    "test": [
      "2026-01-19",
      "2026-02-07"
    ]
  },
  "features": {
    "recent_from_days": 10,
    "recent_to_days": 4,
    "holiday_window_days": 2,
    "extra_targets_per_obs": 2,
    "asof_step_min": 15,
    "asof_max_h": 3,
    "network_window_min": 60,
    "load_window_min": 60
  },
  "weather": {
    "start_date": "2025-02-01",
    "end_date": "2026-02-10",
    "cell_deg": 0.25,
    "pause_s": 2,
    "fog_vis_m": 1000,
    "severity_bounds_m": [
      1000,
      500,
      200
    ],
    "vis_cap_m": 5000
  },
  "model": {
    "quantiles": [
      0.1,
      0.5,
      0.9
    ],
    "num_leaves": 63,
    "learning_rate": 0.05,
    "min_data_in_leaf": 200,
    "feature_fraction": 0.9,
    "max_trees": 2000,
    "early_stop": 100,
    "lgbm_min_gain_vs_baseline": 0.1,
    "weather_kept_unless_worse": true
  },
  "risk": {
    "min_dwell_min": 2,
    "mc_samples": 2000,
    "transfer": {
      "median_min": 8,
      "log_sigma": 0.49,
      "clip_min": [
        2,
        60
      ],
      "profile_multiplier": {
        "FAST": 0.8,
        "STANDARD": 1.0,
        "STEP_FREE": 1.5
      },
      "backtest_profile_mix": {
        "FAST": 0.25,
        "STANDARD": 0.6,
        "STEP_FREE": 0.15
      }
    }
  },
  "policy": {
    "theta_alert": 0.5,
    "theta_alert_grid": [
      0.4,
      0.5,
      0.6
    ],
    "theta_clear": 0.2,
    "theta_missed": 0.95,
    "debounce_ticks": 2,
    "cooldown_min": 30,
    "plan_b_min_p_make": 0.8,
    "plan_b_window_h": 6,
    "expire_after_h": 6,
    "min_slack_min": 10
  },
  "replay": {
    "advance_min": 5
  }
}
```

---

## 9. Implementation phases

The research, source choice and feasibility phases from the earlier roadmap are finished; this document is their output. Each phase below lists what it produces and how to check it is done.

### Phase 1: Setup and download (~2 h) · **mostly done**
- **Done (18 Dec 2026):**
  - D1 and D3 are in `data/raw/`;
  - `config/holidays.csv` and `config/station_renames.csv` are written;
  - all download-day checks passed (Section 2).
- **Left:**
  - `pip install pyarrow`;
  - `pipeline/check_raw.py` re-runs the checks so they're repeatable, and writes `reports/data_card.md`.
- **Done when:** `check_raw.py` reproduces the numbers in Section 2.

### Phase 2: Data preparation (~5 h) · needs 1
- **Tasks:** the Section 4 steps 1–10, plus `fetch_weather.py`.
- **Output:** `data/processed/*.parquet` and `reports/data_card.md`.
- **Done when:** `tests/test_data.py` passes, and the data card lists counts and everything dropped.

### Phase 3: Exploratory analysis (~3 h) · needs 2
These questions are answered in `reports/eda.md`:
1. How is delay spread at CNB, by month and by `type_code`?
2. How does Δ grow with `stops_ahead`?
3. Do trains recover time near their final stop?
4. In fog hours (visibility < 1 km), are delays and delay growth higher than in clear hours (training dates only)?
5. Do missing reports cluster by station?
6. How much does delay vary by hour of day?

- **Done when:** each question has a chart and a one-line answer.
- Nothing in the plan changes based on these results except the report text.

### Phase 4: Training rows (~3 h) · needs 2
- **Tasks:** `build_rows.py` (Section 5.1 and 5.2, V1 and V2 columns).
- **Output:** `data/processed/rows_{train,val,test}.parquet`.
- **Done when:** `tests/test_leakage.py` passes, and rebuilding gives byte-identical files.

### Phase 5: Models and evaluation (~4 h) · needs 4
- **Tasks:**
  - B0, B1, Ridge, LGBM-V1, LGBM-V2;
  - apply the gates (Section 6.3);
  - run the test set once;
  - export (Section 6.4).
- **Output:** `model/*.json` and `reports/model_report.md`.
- **Done when:** the parity test passes and the report shows every Section 6.2 metric and breakdown.

### Phase 5b: Model comparison (~2 h) · needs 5
- **Tasks:** `train/compare_models.py` runs LightGBM, XGBoost, CatBoost and Random Forest under identical conditions (Section 6.5).
- **Output:** `reports/model_comparison.md`; `model/choice.json` records the best model and what ships.
- **Done when:** every model has validation and test metrics, and the shipped model has an exporter that passes the parity test.

### Phase 6: Core logic and backtest (~4 h) · needs 5b
- **Tasks:**
  - `quantiles.py` (sampling), `risk.py`, `policy.py`, plan B;
  - `backtest.py` on validation (choose θ_alert), then test once.
- **Output:** `reports/backtest_report.md` and the final `params.json`.
- **Done when** the policy tests show:
  - a single bad tick sends nothing;
  - a certain miss (leg 2 gone, leg 1 not yet at CNB) is sent at once;
  - RECOVERED needs 2 calm ticks;
  - the cooldown holds;
  - identical inputs give an identical p_miss.

### Phase 7: AWS app (~6 h) · needs 6
- **Tasks:**
  - install the AWS SAM CLI;
  - `template.yaml` (table, index, stream, TTL, bus, rule, scheduler, S3 bucket for the replay files, 4 functions, SNS topic, dead-letter queue);
  - `scripts/load_tables.py` and `build_replay.py` (test-period events to S3, one file per date);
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
4. **Visibility is a weather-model forecast, not a measurement.** Grid cells are about 25 km, and real fog is very local.
   - Before Oct 2025 the model hardly varies visibility, so it **misses some early-2025 fog**: a humidity-based fog rule flags 1.6% of Feb 2025 hours, visibility 0%.
   - The model's fog examples therefore come from Oct 2025 onwards, which covers the whole training fog season (Dec 2025).
5. **Data gaps.** About 4.9% of station reports are missing. There are no intermediate departure times (hence the 2-minute rule) and no cancellation flag (hence the "not run" rule).
6. **Transfer time is an assumption.** There is no public data on transfer times at CNB. The range (median 8 min, 90th percentile 15 min) and the profiles are stated, not measured, and the backtest's true transfer times are drawn from the same assumption.
7. **Hidden causes.** Freight traffic, maintenance blocks, accidents and protests are not in any dataset, so some large delays can't be predicted.
8. **One timetable copy.** `combined_schedule.csv` is a single copy of the timetable. Stop lists didn't change during the year (checked), but if a train's scheduled *times* were revised mid-year, its event times for earlier dates are off by that revision. The 96.5% of runs with perfect time order suggests this is rare, but it can't be ruled out.

## 11. What changed from the previous (Netherlands) design

| Previous | Now |
|---|---|
| Dutch GTFS-RT live feed, polled every minute | Replay of recorded Indian data, one tick = 5 simulated min |
| Delays in seconds, minute-by-minute snapshots | Delays in minutes, one report per station passed |
| Feed health, silence ratio, report-age inputs | Replaced by `mins_since_report` and `overdue_min`, learned from real gaps between station reports. Missing reports are replayed as real gaps |
| Transfer time drawn at random, with profiles | Kept as a range with profiles (an assumption), re-centred for big Indian junctions: median 8 min, 90th percentile 15 min |
| Five quantiles | Three quantiles (0.1 / 0.5 / 0.9) |
| Simulator for training | No simulated data anywhere |
| EventBridge Pipe for the outbox | DynamoDB stream triggers NotifyFn directly |
| ROUTE index items | Schedules cached in Lambda memory (a few hundred trains) |
| SMS and email | Email only |
| Weather as an optional add-on | Weather with real visibility (V2) tested against no weather (V1), with a fixed rule to keep it |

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
- [Open-Meteo Historical Forecast API](https://open-meteo.com/en/docs/historical-forecast-api)
- [datameet/railways](https://github.com/datameet/railways)
- [Kaggle: Indian Railway Delay Dataset (simulated, not used)](https://www.kaggle.com/datasets/vishwassrivastava1/indian-railway-delay-dataset)
