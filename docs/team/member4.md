# Member 4: frontend, demo and final documentation

**Goal:** what people see. A small web app where a passenger registers a two-train journey through Kanpur Central (CNB) and watches its risk live. Then a demo that runs the three scenarios reliably, and a README with the real results.

**You own:** `frontend/` (new), `scripts/replay_fast.py`, the README's results and limitations, and the demo script/slides.
**Read first:** [NEXT_STEPS.md](../../NEXT_STEPS.md) (the step-by-step plan for this work, with code), design.md §1, §7 (what the app does), §10 (limitations), contract C3 in [README.md](README.md).

## Start today, without the backend

Contract C3 fixes the API's JSON. Build the whole UI against **mock JSON files** for the three scenarios (connected, at risk then recovered, missed with plan B), then switch to the real API when Member 1 deploys it. Only the API base URL and the signing change.

## Tasks, in order

| # | Task | Done when |
|---|---|---|
| 1 | **Set up `frontend/`**: one static page (Vite + React, or plain HTML/JS; these are open-source build libraries, the output is static files). A mock mode reads `frontend/mock/*.json`. **AWS only:** no third-party hosting, auth, analytics, maps or fonts from other services | `npm run dev` shows the mock journeys |
| 2 | **`frontend/public/trains.json`**: a small script (`frontend/scripts/export_trains.py`) builds the scope trains with `eval.backtest.World` (as `scripts/load_tables.py` does, so the form and the API agree) and writes, per scope train: number, name, type, CNB scheduled arrival/departure, stops after CNB, and the days it runs, plus the alert threshold and replay dates from `config/params.json` (NEXT_STEPS.md Step 2). Only codes and names, no delay data (no licence) | The file loads in the form |
| 3 | **Register form**: date (19 Jan – 7 Feb 2026, the replay period; the API refuses journeys whose leg 2 has already left at the current replay time), leg 1 train (trains arriving at CNB), leg 2 train (trains leaving CNB 10 min – 6 h later), destination (stops after CNB on leg 2), email. Filter each dropdown from the previous choice; show the change time and slack | Invalid choices can't be submitted; the API's 400 messages are shown next to the field |
| 4 | **Journey status page**: state badge (OK / AT RISK / ENDED with reason), `p_miss` as a big percentage plus a line chart of `p_miss_history` with the alert line at `theta_alert` (0.6, from `config/params.json` via trains.json), both trains' predicted delay at CNB as q50 with the q10–q90 range, plan B card, list of emails sent, "as of" replay time. Poll every 10 s | Renders all 3 mock scenarios correctly |
| 5 | **Real API**: sign requests with SigV4 using the **AWS SDK for JavaScript v3**: `fromCognitoIdentityPool` (`@aws-sdk/credential-providers`) for guest credentials and `SignatureV4` (`@smithy/signature-v4`, part of the SDK) with `Sha256` from `@aws-crypto/sha256-js`; service `lambda`, region `ap-south-1`. Send `x-fogguard-owner` (contract C3) on every call. Keep the owner key and journey ids in `localStorage`; losing the key loses access to those journeys | Works against Member 1's deployed stack |
| 6 | **Demo driver** (**done**, by Member 1): `python eval/pick_demo.py` writes `build/demo_scenarios.json`; `python scripts/replay_fast.py --email <you> [--only S3] [--assert]` registers each scenario's journey and replays it (about 1 min each). Present it | S1, S2 and S3 pass twice in a row (verified on the deployed stack) |
| 6b | **Deploy the frontend to AWS**: `npm run build`, then `aws s3 sync frontend/dist s3://<FrontendBucket> --delete` and a CloudFront invalidation (Member 1 adds the bucket and distribution, task 11). Put the API URL, identity pool id and region in the built config | The app works from `FrontendUrl` |
| 7 | **Demo**: script for a 5-minute run (register S3 → fast replay → AT_RISK email arrives with plan B → MISSED), with a backup screen recording | Dry run done with the whole team |
| 8 | **README and limitations**: setup, data sources and licences (design.md §2), the test-set results from Member 2 and Member 3, and design.md §10's limitations in plain words. Move the data-validation summary in from [DATA_VALIDATION.md](../DATA_VALIDATION.md) | Reviewed by all members |
| 9 | **Usability test**: 3 people outside the team use the hosted site with no help ("would someone who isn't on the team know what to do?"); note where they hesitate and fix the wording or layout | Notes and fixes merged |
| 10 | **Mobile and accessibility check**: phone-width layout, keyboard-only use, screen-reader labels, colour plus words for every state | Checked on a real phone and with the keyboard |
| 11 | **Demo video and submission**: the narration script ([docs/demo_video_script.md](../demo_video_script.md)), the ElevenLabs voice-over, the video (under 3 min, captions), the YouTube upload, and the submission texts | Video uploaded, form submitted |

## Edge cases you must handle

- **Accessibility:** every input has a label; state is shown in text, not only colour (e.g. "AT RISK" plus colour); the chart has a text summary ("68% chance of missing, up from 41% an hour ago"); everything works with the keyboard.
- **Times:** show IST ("17:40 IST") everywhere. The API sends ISO times with +05:30; don't let the browser convert them to the viewer's timezone.
- **No plan B** (`plan_b: null`): say "No reliable later train within 6 hours".
- **Leg 1 already reported at CNB:** show the actual delay, not a range.
- **Ended journeys:** stop polling and show the final reason.
- **API errors and slow responses:** show a clear message and keep the last good data on screen; never a blank page.
- **Unconfirmed email:** remind the user to confirm the SNS subscription email, or no alerts will arrive.
- **Don't put AWS keys in the frontend.** Only the Cognito identity pool id is public, and its role can do one thing.

## You receive / hand over

- **From Member 1:** API URL, identity pool id, region, frontend bucket and `FrontendUrl`; a working CLI.
- **From Member 3:** demo scenarios (`pick_demo.py` output) and backtest numbers.
- **From Member 2:** model results and charts for the README.
