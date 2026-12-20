# Next steps: frontend, hosting, demo, final docs

This file is the work plan for the last part of the project. Follow it top to bottom.

- Where this file and an older doc disagree, **this file wins** (see §9).
- [design.md](design.md) is still the source of truth for how the system works.
- Contract C3 in [docs/team/README.md](docs/team/README.md) is still the source of truth for the API.

---

## 1. Where the project is (19 Dec 2026)

| Part | State |
|---|---|
| Data, model, risk, alert policy, backtest (Phases 1–6) | Done. Results are in `reports/` |
| AWS backend (Phase 7) | **Deployed.** Stack `fogguard`, account 126326958138, region `ap-south-1`. All 4 Lambdas, DynamoDB, SNS, SQS, EventBridge, Cognito identity pool and 4 alarms are working |
| Demo driver | Done. `eval/pick_demo.py` and `scripts/replay_fast.py --assert` pass scenarios S1, S2 and S3 on the deployed stack |
| API for the browser | Done and checked. Cognito guest credentials, SigV4 signing, the `x-fogguard-owner` key, CORS for `http://localhost:5173`. One guest can't see another guest's journeys |
| Tests | `pytest`: 54 pass |
| **Frontend** | **Built (19 Dec), Steps 1–7 done.** `frontend/` works against the deployed API: the register → status → cancel flow was tested in a real browser and with `frontend/scripts/api_check.mjs`. The code is the source of truth now; the snippets below are how it was built |
| **Frontend hosting** (S3 + CloudFront) | **Done (19 Dec)**: https://d2ip5vbycp9nkk.cloudfront.net (§6) |
| Final README (results, limitations) | Not started |

**What's left:**
1. Build the web app.
2. Host it on AWS.
3. Rehearse the demo.
4. Finish the README.

---

## 2. Rules so nothing conflicts

1. **Work on a branch**, for example `frontend`, and merge through a pull request. `python -m pytest` must still pass.
2. **Files you create or change:**
   - everything under `frontend/` (new);
   - `template.yaml`, only the additions in §6;
   - `.gitignore`: 3 new lines (§3);
   - `README.md`, in §8.
3. **Don't change** these:
   - `functions/`, `fogmode/`, `scripts/`, `config/params.json`;
   - the API's request and response shape.
   If the frontend needs an API change, ask the backend owner first. That change must also update contract C3 in the same pull request.
4. **AWS only.** Everything that runs must be an AWS service. That rules out:
   - Netlify, Vercel, Firebase, Supabase;
   - Google Fonts, CDNs for scripts;
   - analytics, map tiles.

   Open-source npm libraries are fine, because they are bundled into the static files.
5. **Never commit** any of these:
   - `data/`;
   - AWS keys;
   - `frontend/.env.local`;
   - real email addresses.
6. **Don't run `scripts/load_tables.py` again.** It resets the replay clock and every RUN item, which breaks a demo someone else is running.
7. **The replay clock is shared** (one CLOCK item for everyone). Only one person drives it at a time (§7). When someone runs `replay_fast.py` or `fogmode_cli.py tick --set-clock`, it moves the clock for all journeys, including yours.

---

## 3. Setup (once)

**What you need:**
- Python 3.13 and the data. Follow README "Data" and "Setup"; `data/processed/stops.parquet` must exist.
- **Node.js 20 LTS or newer**: run `node -v` to check.
- The AWS CLI, logged in to the project account with `aws login --profile fogguard`.

**Credentials that renew themselves (once per machine).** Add this profile to `~/.aws/config`. It's the README "Deploy" fix for Windows blocking the `awscrt` DLL:
```ini
[profile fogguard-auto]
credential_process = "C:\Program Files\Amazon\AWSCLIV2\aws.exe" configure export-credentials --profile fogguard --format process
region = ap-south-1
```
Then, in each new terminal, run `$env:AWS_PROFILE="fogguard-auto"` (PowerShell) before any SAM or Python AWS command.

- The short-lived keys renew themselves.
- **Only the `aws login` session itself ends** (after some hours). Then run `aws login --profile fogguard` again; nothing needs redeploying.
- The deployed app never uses your login, so it keeps running when your session ends.

**Get the stack outputs** (you need `ApiUrl` and `IdentityPoolId`):
```powershell
aws cloudformation describe-stacks --stack-name fogguard --query "Stacks[0].Outputs" --output table
```

**Add these lines to `.gitignore`:**
```
frontend/node_modules/
frontend/dist/
frontend/.env*.local
```

---

## 4. Build the app (Steps 1–6)

**Fixed choices**, so nobody has to decide them again:

| Topic | Choice |
|---|---|
| Framework | **Vite + React, plain JavaScript** (no TypeScript) |
| Routing | Hash routing, with no router library: `#/` is the register form, `#/journey/<id>` is a status page. Hash routes need no server rewrite rules on CloudFront |
| Chart | Hand-written inline `<svg>` polyline (about 30 lines). **No chart library** |
| Styling | One plain CSS file, no UI kit. Fonts are open-source npm packages (`@fontsource/big-shoulders-display`, `atkinson-hyperlegible`, `ibm-plex-mono`) **bundled into the build**, so they are served from our own S3/CloudFront, not a font service |
| Runtime dependencies (only these) | `react`, `react-dom`, `@aws-sdk/client-cognito-identity`, `@aws-sdk/credential-provider-cognito-identity` (the browser-only parts; `@aws-sdk/credential-providers` pulls in Node-only code and breaks the build), `@smithy/signature-v4`, `@smithy/protocol-http`, `@aws-crypto/sha256-js` |
| Config | Vite environment variables in `frontend/.env.local` (git-ignored) |

**Target layout:**
```
frontend/
  index.html
  package.json
  vite.config.js
  .env.local                 (not committed)
  public/trains.json         (made by Step 2; committed)
  mock/S1.json S2.json S3.json new.json live.json   (Step 3; committed)
  scripts/api_check.mjs      (smoke test of the deployed API, called like the browser)
  src/rules.js rules.test.js (dropdown rules = the API's checks; `npm test`)
  scripts/export_trains.py
  src/main.jsx  App.jsx  api.js  time.js  Register.jsx  Status.jsx  Chart.jsx  styles.css
```

### Step 1: create the project

```powershell
cd frontend   # create the folder first
npm create vite@latest . -- --template react
npm install @aws-sdk/client-cognito-identity @aws-sdk/credential-provider-cognito-identity @smithy/signature-v4 @smithy/protocol-http @aws-crypto/sha256-js
```

**Windows Application Control** blocks Rollup's unsigned native add-on (`rollup.win32-x64-msvc.node`), so `package.json` overrides
Rollup with its WebAssembly build (`"overrides": {"rollup": "npm:@rollup/wasm-node@^4.30.0"}`). Same output, no native file.

```powershell
```

1. Delete the Vite demo content: the logo assets and the counter.
2. Set the dev port in `vite.config.js`, because the backend's CORS allows only `http://localhost:5173`:
```js
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
export default defineConfig({ plugins: [react()], server: { port: 5173, strictPort: true } });
```
3. Create `frontend/.env.local`:
```
VITE_MOCK=1
VITE_API_URL=<ApiUrl from the stack outputs>
VITE_IDENTITY_POOL_ID=<IdentityPoolId from the stack outputs>
VITE_REGION=ap-south-1
```

**Done when:** `npm run dev` opens an empty page on http://localhost:5173.

### Step 2: `public/trains.json` (the data for the form's dropdowns)

Older docs mention `routes.parquet`. **That file doesn't exist.** Build the list the same way the backend loads its trains: from `eval.backtest.World`, as `scripts/load_tables.py` does. Then the dropdowns and the API agree.

`frontend/scripts/export_trains.py`:
```python
"""Writes frontend/public/trains.json for the register form: scope trains, CNB times, stops after CNB, run dates.
Codes, names and timetable only: no delay data (the dataset has no licence). Run from the repo root."""
import json, pathlib, sys
import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from eval.backtest import World  # noqa: E402

params = json.loads((ROOT / "config" / "params.json").read_text())
world = World(params)
first, last = params["split"]["test"]
lead_in = (pd.Timestamp(first) - pd.Timedelta(days=3)).date().isoformat()  # leg 2 may have started up to 2 days earlier
stations = pd.read_parquet(ROOT / "data" / "processed" / "stations.parquet").set_index("station_code").name.to_dict()
td = pd.read_csv(ROOT / "data" / "raw" / "train_details.csv", dtype={"train_no": str}, usecols=["train_no", "train_name"])
names = td.assign(train_no=td.train_no.str.zfill(5)).drop_duplicates("train_no").set_index("train_no").train_name.to_dict()
num = lambda v: None if pd.isna(v) else float(v)
trains = [{"train_no": tr, "name": names.get(tr) or tr, "type_code": t["type_code"],
           "cnb_arr_min": num(t["cnb_arr_min"]), "cnb_dep_min": num(t["cnb_dep_min"]),
           "after_cnb": [{"code": s["code"], "name": stations.get(s["code"], s["code"])}
                         for sn, s in sorted(t["stops"].items()) if sn > t["hub_sn"]],
           "run_dates": sorted(d for (x, d) in world.runs if x == tr and lead_in <= d <= last)}
          for tr, t in sorted(world.trains.items())]
out = {"replay": {"first": first, "last": last}, "theta_alert": params["policy"]["theta_alert"],
       "min_slack_min": params["policy"]["min_slack_min"], "max_slack_min": params["policy"]["plan_b_window_h"] * 60,
       "trains": trains}
assert len(trains) == 92 and all(t["run_dates"] for t in trains)
(ROOT / "frontend" / "public" / "trains.json").write_text(json.dumps(out, separators=(",", ":")))
print(f"{len(trains)} trains written")
```
Run it from the repo root: `python frontend/scripts/export_trains.py`. It prints `92 trains written`.

**What the fields mean:**
- `cnb_arr_min` and `cnb_dep_min` are **minutes after midnight IST of that train's journey date**. They can be above 1440 when the train reaches CNB the day after it starts.
- `null` means the train doesn't arrive at CNB, or doesn't depart from it.

**Done when:** the file exists and is under about 200 KB. Commit it.

### Step 3: mock data (build the whole UI before touching AWS)

Make **real** responses into mocks, so the mocks can't drift from contract C3:
1. Drive the replay (§7 tells you how to drive the shared clock safely):
   ```
   python scripts/replay_fast.py --email <a confirmed test address> --assert
   ```
   It prints each scenario's journey id.
2. Save each journey as a mock:
   ```
   python scripts/fogmode_cli.py get <id>     # prints the status code, then the JSON: save the JSON as frontend/mock/S1.json
   ```
   Do the same for S2 and S3.
3. Write `frontend/mock/new.json` by hand: a copy of S1 with these changes:
   - `"state": "OK"`, `"end_reason": null`, `"as_of": null`;
   - `"p_miss": null`, `"p_miss_history": []`, `"notifications": []`;
   - both `delay_min` set to `null`;
   - `"email": "pending"`.

   That is what a journey looks like before its first evaluation.

The mocks contain no email address: the API returns only the subscription status.

**Done when:** the 4 JSON files exist and parse.

### Step 4: `src/api.js` and `src/time.js` (signing, owner key, mock mode)

This is the part that is easiest to get wrong. Use this code as it is:

```js
// src/api.js
import { CognitoIdentityClient } from "@aws-sdk/client-cognito-identity";
import { fromCognitoIdentityPool } from "@aws-sdk/credential-provider-cognito-identity";
import { SignatureV4 } from "@smithy/signature-v4";
import { HttpRequest } from "@smithy/protocol-http";
import { Sha256 } from "@aws-crypto/sha256-js";

const env = import.meta.env;
export const MOCK = env.VITE_MOCK === "1";
const signer = MOCK ? null : new SignatureV4({
  service: "lambda", region: env.VITE_REGION, sha256: Sha256,
  credentials: fromCognitoIdentityPool({ identityPoolId: env.VITE_IDENTITY_POOL_ID, client: new CognitoIdentityClient({ region: env.VITE_REGION }) }),
});

// One random key per browser (contract C3): 24 random bytes = 32 base64url characters. Losing it loses access to its journeys.
export function ownerKey() {
  let k = localStorage.getItem("fogguard.owner");
  if (!k) {
    const b = crypto.getRandomValues(new Uint8Array(24));
    k = btoa(String.fromCharCode(...b)).replace(/\+/g, "-").replace(/\//g, "_");
    localStorage.setItem("fogguard.owner", k);
  }
  return k;
}

export async function api(method, path, body) {
  if (MOCK) return mock(method, path);
  const url = new URL(path, env.VITE_API_URL);
  const req = new HttpRequest({
    method, protocol: "https:", hostname: url.hostname, path: url.pathname,
    headers: { host: url.hostname, "content-type": "application/json", "x-fogguard-owner": ownerKey() },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const { headers } = await signer.sign(req);
  delete headers.host; // the browser sets Host itself (it is signed, and matches)
  const r = await fetch(url, { method, headers, body: req.body });
  const data = r.status === 204 ? null : await r.json().catch(() => null);
  if (!r.ok) throw Object.assign(new Error(data?.error || `Request failed (${r.status})`), { status: r.status });
  return data;
}

const mocks = import.meta.glob("../mock/*.json", { eager: true, import: "default" });
async function mock(method, path) {
  if (method === "POST") return { journey_id: "live", leg2_journey_date: "2026-01-22", email: "pending" };
  if (method === "DELETE") return null;
  const id = path.split("/").pop();
  const m = mocks[`../mock/${id}.json`];
  if (!m) throw Object.assign(new Error("no such journey"), { status: 404 });
  return m;
}
```

Journey ids are kept in `localStorage` too, under the key `fogguard.journeys`, as a JSON array of `{id, leg1, leg2, journey_date}`. The register page lists them under "Your journeys".

```js
// src/time.js: the API sends "2026-01-19T18:15:00+05:30". Never pass it through new Date() for display,
// or the browser shows it in the viewer's timezone. Cut the string instead.
export const hhmm = (iso) => (iso ? `${iso.slice(11, 16)} IST` : "–");
export const day = (iso) => (iso ? new Date(iso.slice(0, 10) + "T00:00:00Z").toLocaleDateString("en-IN", { day: "numeric", month: "short", timeZone: "UTC" }) : "–");
```

**Done when:** in mock mode, `#/journey/S1`, `S2`, `S3`, `new` and `live` (S3 mid-journey, AT RISK) each load their JSON.

### Step 5: the register form (`#/`)

**Fields, in this order.** Each dropdown is filtered by the choices above it:

| Field | Options | Rule (same as the API's check) |
|---|---|---|
| Date | A date input, limited to `replay.first` … `replay.last` (19 Jan – 7 Feb 2026) | Label it "Date leg 1 starts its run". This is `journey_date` in the API: leg 1's start date, which can be the day before it reaches Kanpur |
| Leg 1 train (arrives at Kanpur) | Trains with `cnb_arr_min != null` and the date in `run_dates` | Show "12180 – NAME, arr 10:45" |
| Leg 2 train (departs Kanpur) | Trains other than leg 1, with `cnb_dep_min != null`, for which some offset `k` in [+1, 0, −1, −2] days works (see below) | Show "14110 – NAME, dep 11:05 · change time 20 min" |
| Destination | Leg 2's `after_cnb` | Show "BZM – station name" |
| Transfer profile | FAST / STANDARD / STEP_FREE, default STANDARD | Label: "How fast can you change platforms?" |
| Email | `type="email"`, required | — |

For leg 2, an offset `k` works when:
- the date `d2 = date + k` is in `run_dates`; and
- `slack = k·1440 + cnb_dep_min − leg1.cnb_arr_min` is between `min_slack_min` (10) and `max_slack_min` (360).

Pick the first `k` that works, in the order `+1, 0, −1, −2`, as the API does. Show the slack ("change time") next to the train.

**Submitting:**
1. Send `POST /journeys` with the body from contract C3.
2. Save `journey_id` in `fogguard.journeys`, then go to `#/journey/<id>`.
3. The response may be one of these:
   - **201 or 200:** if `email == "pending"`, show this box on the status page: *"Check your inbox for an email from AWS Notifications titled 'Subscription Confirmation' and click the link, or no alerts will reach you."*
   - **400:** show `error` next to the form; don't clear the form. A common one is *"train X has already left Kanpur Central at the replay time (…)"*: the shared clock is past this journey. Show the message as it is; it includes the replay time.
   - **429:** *"Too many new email addresses today. Use an address that is already confirmed, or try tomorrow."*
   - **401 or network error:** *"Could not reach the service. Try again."* Keep the form filled in.

**Done when:** an invalid combination can't be chosen, and the API's 400 messages appear next to the form.

### Step 6: the status page (`#/journey/<id>`)

Show these from the GET response (field names are as in contract C3):

1. **State badge**, as text **and** colour, never colour alone:
   - **OK**: green.
   - **AT RISK**: amber.
   - **ENDED** depends on `end_reason`:
     - CONNECTED: green.
     - MISSED: red.
     - EXPIRED or CANCELLED: grey.
2. **Chance of missing the connection:** `p_miss` as a big percentage, rounded. If it is `null`, show "Waiting for the first check".
3. **Chart** (`Chart.jsx`, inline SVG):
   - plot `p_miss_history` (x = `as_of`, y = 0–100%);
   - draw a dashed line at **`theta_alert` from trains.json (0.6)**;
   - add the text summary under it, as in *"68% chance of missing, up from 41% an hour ago"*. Compare with the entry 12 ticks earlier, or the first entry.
4. **The two trains:** number, name, scheduled time at CNB (`hhmm(sched_cnb)`; arrival for leg 1, departure for leg 2), and the delay at CNB:
   - if `reported_at_cnb` is true: "Actually 45 min late";
   - else: "About 73 min late (likely 62–94)", using q50 (q10–q90) rounded;
   - if `delay_min` is null: "No estimate yet".
5. **Plan B card:** `plan_b.train_no`, `name`, `hhmm(sched_cnb_dep)`, and "`p_make` chance to catch". If `plan_b` is `null`: "No reliable later train within 6 hours".
6. **Emails sent:** the `notifications` list, showing kind, `hhmm(created_at)` and status.
7. **"As of"** replay time: `day(as_of) hhmm(as_of)`, with a note: "Replay of recorded data, not live".
8. **Email status:**
   - `pending`: the confirmation reminder from Step 5;
   - `unsubscribed`: "This address unsubscribed; register again to subscribe it again."
9. **Cancel button:** `DELETE` with a confirmation dialog, then reload the page.

**Polling:**
- GET every **10 s** while `state != "ENDED"`; stop when it has ended.
- On an error, **keep the last good data on screen** and show a small "Last updated hh:mm, retrying…" line. Never show a blank page.
- A 404 shows "Journey not found (it may belong to another browser)" and removes the id from `fogguard.journeys`.

**Accessibility:**
- every input has a `<label>`;
- everything works with the keyboard (Tab, Enter);
- badges carry text;
- the chart has `role="img"` with the summary as `aria-label`;
- colour contrast is at least 4.5:1.

**Done when** each mock renders correctly:
- `#/journey/S1` shows ENDED · CONNECTED, with no emails.
- `S2` shows AT_RISK then RECOVERED.
- `S3` shows MISSED, with a plan B card.
- `new` shows the waiting state.

---

## 5. Switch to the real API (Step 7)

1. Set `VITE_MOCK=0` in `.env.local` and restart `npm run dev`.
2. Set the clock before a journey you want to test, for example S3's start (§7):
   ```
   python scripts/fogmode_cli.py tick --set-clock 2026-01-22T07:45:00+05:30
   ```
3. Register S3 in the browser:
   - date 2026-01-21 (leg 1's start date; it reaches Kanpur on the 22nd);
   - leg 1 12312;
   - leg 2 12488;
   - destination PRYJ;
   - STANDARD;
   - a test email you can open.
4. Run a few ticks (§7) and watch the page update.

**Checks:**
- **The same journey in another browser profile** (another owner key) returns 404.
- **401 → `x-fogguard-owner` is missing, or doesn't match `[A-Za-z0-9_-]{32,128}`.**
- **A CORS error** in the console means the page isn't on exactly `http://localhost:5173`.
- **403 → the request wasn't signed for service `lambda` and region `ap-south-1`.**

**Done when:** register → status → updates → cancel all work against the deployed stack.

---

## 6. Host it on AWS: S3 + CloudFront (Step 8)

**Done (19 Dec): https://d2ip5vbycp9nkk.cloudfront.net** (bucket `fogguard-frontendbucket-gkmcdmlrdg5l`, distribution
`E1OF83Q0ROK2W0`, both also stack outputs). Checked: HTTPS 200, http → https 301, the bucket URL 403, and the fog demo,
register, status and cancel from the hosted page. The sections below record how it was built.

### 6a. Add to `template.yaml`

Add the resources under `Resources:` and the outputs under `Outputs:`. Don't change anything else.

```yaml
  # Frontend (NEXT_STEPS.md §6): a private bucket, served only through CloudFront (Origin Access Control), HTTPS only
  FrontendBucket:
    Type: AWS::S3::Bucket
    Properties:
      PublicAccessBlockConfiguration: {BlockPublicAcls: true, BlockPublicPolicy: true, IgnorePublicAcls: true, RestrictPublicBuckets: true}
      BucketEncryption:
        ServerSideEncryptionConfiguration: [{ServerSideEncryptionByDefault: {SSEAlgorithm: AES256}}]

  FrontendOAC:
    Type: AWS::CloudFront::OriginAccessControl
    Properties:
      OriginAccessControlConfig:
        Name: !Sub "${AWS::StackName}-frontend"
        OriginAccessControlOriginType: s3
        SigningBehavior: always
        SigningProtocol: sigv4

  FrontendCdn:
    Type: AWS::CloudFront::Distribution
    Properties:
      DistributionConfig:
        Enabled: true
        DefaultRootObject: index.html
        PriceClass: PriceClass_200            # includes India
        HttpVersion: http2
        Origins:
          - Id: site
            DomainName: !GetAtt FrontendBucket.RegionalDomainName
            OriginAccessControlId: !GetAtt FrontendOAC.Id
            S3OriginConfig: {OriginAccessIdentity: ""}
        DefaultCacheBehavior:
          TargetOriginId: site
          ViewerProtocolPolicy: redirect-to-https
          CachePolicyId: 658327ea-f89d-4fab-a63d-7e88639e58f6   # AWS managed policy "CachingOptimized"
          Compress: true

  FrontendBucketPolicy:
    Type: AWS::S3::BucketPolicy
    Properties:
      Bucket: !Ref FrontendBucket
      PolicyDocument:
        Statement:
          - Effect: Allow
            Principal: {Service: cloudfront.amazonaws.com}
            Action: s3:GetObject
            Resource: !Sub "${FrontendBucket.Arn}/*"
            Condition: {StringEquals: {"AWS:SourceArn": !Sub "arn:aws:cloudfront::${AWS::AccountId}:distribution/${FrontendCdn}"}}
          - Effect: Deny
            Principal: "*"
            Action: "s3:*"
            Resource: [!GetAtt FrontendBucket.Arn, !Sub "${FrontendBucket.Arn}/*"]
            Condition: {Bool: {"aws:SecureTransport": "false"}}
```

Outputs:
```yaml
  FrontendBucketName:
    Value: !Ref FrontendBucket
  FrontendDistributionId:
    Value: !Ref FrontendCdn
  FrontendUrl:
    Value: !Sub "https://${FrontendCdn.DomainName}"
```

### 6b. CORS (as deployed, 19 Dec)

The API's CORS reads the CloudFront address from the stack itself, so there is no parameter and no second round:
`AllowOrigins: ["http://localhost:5173", !Sub "https://${FrontendCdn.DomainName}"]`. (A first attempt with a
`CommaDelimitedList` parameter didn't work: for an existing stack SAM keeps a parameter's previous value, not its new
`Default`, so CORS silently stayed localhost-only.)

### 6c. Deploy

`powershell -File scripts/deploy.ps1` (add `-Demo` to keep the demo loop running). One round.

### 6d. Upload the site

```powershell
cd frontend
npm run build
aws s3 sync dist s3://<FrontendBucketName> --delete
aws cloudfront create-invalidation --distribution-id <FrontendDistributionId> --paths "/*"
```

- The build reads `.env.local`. Build with `$env:VITE_MOCK="0"; npm run build` (an environment variable beats `.env.local`), or the hosted site shows sample data.
- Run the invalidation after every upload, or CloudFront keeps serving the old `index.html` for up to a day.

**Done when:**
- `FrontendUrl` loads over HTTPS, and http redirects to https;
- the S3 object URL opened directly returns AccessDenied (the bucket is private);
- register, status and cancel work from `FrontendUrl`;
- `python -m pytest` still passes (54).

**Cost:** CloudFront's always-free allowance (1 TB and 10 million requests a month) covers this. The S3 cost is a few cents.

---

## 7. Driving the replay and the demo (Step 9)

**For judging: the demo loop (built, 19 Dec).** `powershell -File scripts/deploy.ps1 -Demo` turns on the EventBridge
Scheduler: every real minute the clock moves 5 replay minutes through 22 Jan 07:45–10:45 (scenario S3), then starts
again, about 36 minutes a round. The home page shows the moving replay clock and a **Try the fog demo** button that fills
in S3; email is optional, and every alert shows on the status page with its full text. A journey from an earlier round
offers "Follow it again from the start". Turn it off with a plain `deploy.ps1` (it fights `replay_fast.py` and manual
ticks). Checked live in a browser on 19 Dec: register → "Risk rising" 87% → next tick "At risk", alert, plan B 15003.

**How the replay works:**
- The app replays 19 Jan – 7 Feb 2026 on **one shared clock**.
- The browser cannot move the clock; only the scripts can.
- Each tick moves the clock 5 replay minutes. It evaluates every active journey and sends due emails.

| Action | Command (repo root, `$env:AWS_PROFILE="fogguard-auto"` first) |
|---|---|
| See the clock | Any journey's `as_of` on the status page |
| Jump the clock | `python scripts/fogmode_cli.py tick --set-clock 2026-01-22T07:45:00+05:30` |
| One tick (+5 min) | `python scripts/fogmode_cli.py tick` |
| Many ticks | `1..90 \| % { python scripts/fogmode_cli.py tick; Start-Sleep 2 }` (90 ticks = 7.5 replay hours) |
| Run the 3 scenarios by script | `python scripts/replay_fast.py --email <confirmed address> --assert` |

- **Jumping back** in time is allowed. It removes reports after the new time.
- **Journeys that have already ended stay ended.** Register again for a fresh copy: a cancelled journey can be registered again; for a finished one, use another browser profile.
- `replay_fast.py` registers through the CLI, with your AWS identity, so its journeys **don't appear in the browser**. For a browser demo, register in the page and drive the clock with `tick`.

**The demo, about 5 minutes (scenario S3, a missed connection in dense fog, with plan B):**

S3 is the backtest's first test-period journey of this kind with fog on leg 1's route (`eval/pick_demo.py`): 12312 NETAJI EXPRESS reaches Kanpur Central late in fog, and the passenger misses 12488 SEEMANCHAL EXP (14:15) on 22 Jan 2026. On the deployed stack the run gave:
- **07:50 replay time:** AT_RISK, 81%. The email says *"Dense fog on its route: visibility 80 m near Shikohabad Jn"*, with plan B 15003 CHAURICHAURAEXP (17:00, 93% catchable).
- **10:20:** MISSED, 96%, with plan B 12398 MAHABODHI EXP (18:00, 94% catchable).

1. **Before the audience arrives:**
   1. Confirm the demo email's SNS subscription (`email` shows `confirmed`).
   2. Set the clock: `tick --set-clock 2026-01-22T07:45:00+05:30`.
2. **On `FrontendUrl`:** register date 2026-01-21, 12312 → 12488, destination PRYJ, STANDARD, the demo email.
3. **Start the tick loop:** `1..35 | % { python scripts/fogmode_cli.py tick; Start-Sleep 2 }`. The page shows `p_miss` rising past the 60% line.
4. **The AT_RISK email arrives** with the fog line and plan B. Show it in the inbox.
5. **Around 10:20 replay time:** state ENDED · MISSED, and the MISSED email arrives.
6. **Optional:** S2, the risk that recovers. Set the clock to `2026-01-19T04:40:00+05:30` and register 12180 → 14110, destination BZM.

Record a backup screen recording of a full dry run. Store it in the project's private S3 bucket or on a team drive, not in git.

**Done when:** the team has done one dry run, and the recording exists.

---

## 8. Final documentation (Step 10)

Update `README.md`:
1. **Status table:** Phase 7 → Done (deployed). Phase 8 → Done, once the demo works. Add a row for the frontend, with `FrontendUrl`.
2. **"Frontend" section:**
   - how to run it locally: `npm install`, `.env.local`, `npm run dev`;
   - how to deploy it (§6d);
   - mock mode.
3. **Results:** the test-set numbers from `reports/model_report.md` and `reports/backtest_report.md`, including the honest ones:
   - on the test period the model is only slightly better than the B1 baseline (+2%);
   - it gains most in fog (+16%);
   - q10–q90 coverage on test is 79.1% (80% target), after the validation calibration in `reports/test_review.md` F6.
4. **Limitations:** design.md §10 in plain words, plus these two:
   - the replay clock is shared;
   - the API URL has no rate limit (AWS WAF would add one for a public launch).
5. **Data validation summary:** move it in from `docs/DATA_VALIDATION.md`.

**Done when:** every team member has reviewed it.

---

## 9. Corrections already made to older docs (19 Dec)

These were wrong in the older docs and are now fixed there. They're listed so nobody follows an old copy:

| Was | Now |
|---|---|
| member4.md task 2: trains.json "from `routes.parquet`" | `routes.parquet` doesn't exist. It is built with `eval.backtest.World` (Step 2) |
| member4.md task 4: "alert line at 0.50" | The alert threshold is **0.6** (`config/params.json` → `policy.theta_alert`), read from trains.json |
| member4.md task 6: demo driver | Marked done (`pick_demo.py`, `replay_fast.py`) |
| README status table: Phase 7 "Not started" | Deployed |
| member1.md task 11: "redeploy with `AllowedOrigin` = that URL" | Done without a parameter: CORS reads the CloudFront address from the stack (§6b) |

If you still find a conflict, this file wins; fix the older doc in the same pull request.

---

## 10. Final checklist

- [ ] `.gitignore` has the 3 frontend lines; `git status` shows no `.env.local`, `node_modules`, `dist` or `data/`.
- [ ] `frontend/public/trains.json` has 92 trains; the dropdowns only offer combinations the API accepts.
- [ ] All 4 mocks render; the real API works on localhost.
- [ ] `FrontendUrl` works over HTTPS; the bucket is not public; CORS allows only localhost and `FrontendUrl`.
- [ ] Times show as "hh:mm IST" whatever the viewer's timezone. Test by switching the computer's timezone.
- [ ] No plan B, ended journeys, API errors and the unconfirmed-email reminder are all handled (Step 6).
- [ ] Keyboard-only use works; state is shown in text, not only colour.
- [ ] `python -m pytest` passes; `sam validate --lint` passes.
- [ ] Demo dry run done; backup recording saved.
- [ ] README updated and reviewed.
