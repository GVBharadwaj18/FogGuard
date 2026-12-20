import { useEffect, useMemo, useRef, useState } from "react";
import { api, remember, saved } from "./api.js";
import { addDays, clock, leg1Options, leg2Options, slackText } from "./rules.js";
import { day, hhmm } from "./time.js";

// Demo scenario S3 (build/demo_scenarios.json): dense fog on 22 Jan. The scheduler loops the replay over its morning
// (template.yaml DemoLoopStart/End), so this journey always has a live story to show.
const DEMO = { date: "2026-01-21", leg1: "12312", leg2: "12488", dest: "PRYJ" };

const PROFILES = [
  ["FAST", "Quick", "light luggage, I know the station"],
  ["STANDARD", "Normal", "most passengers"],
  ["STEP_FREE", "Step-free", "I need lifts or ramps, or travel with family"],
];

const at = (min) => { const c = clock(min); return c.day ? `${c.time} (+${c.day} day)` : c.time; };

export default function Register({ data }) {
  const [f, setF] = useState({ date: "", leg1: "", leg2: "", dest: "", profile: "STANDARD", email: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [replay, setReplay] = useState(null);
  const [demo, setDemo] = useState(false);
  const email = useRef(null);
  const mine = saved();

  useEffect(() => {  // the clock strip moves while the visitor reads; on an error the strip and the demo just hide
    const f = () => api("GET", "/clock").then(setReplay, () => setReplay(null));
    f();
    const t = setInterval(f, 20_000);
    return () => clearInterval(t);
  }, []);

  function tryDemo() {
    setF((s) => ({ ...s, ...DEMO }));
    setDemo(true); setError(null);
    email.current?.focus();
  }

  const l1s = useMemo(() => (data && f.date ? leg1Options(data, f.date) : []), [data, f.date]);
  const leg1 = l1s.find((t) => t.train_no === f.leg1);
  const l2s = useMemo(() => (data && leg1 ? leg2Options(data, leg1, f.date) : []), [data, leg1, f.date]);
  const pick2 = l2s.find((o) => o.t.train_no === f.leg2);
  const dests = pick2?.t.after_cnb ?? [];

  // Changing a choice clears the ones below it, so an invalid combination can't be submitted.
  const order = ["date", "leg1", "leg2", "dest"];
  const set = (k, v) => { if (order.includes(k)) setDemo(false); setF((s) => {
    const n = { ...s, [k]: v };
    if (order.includes(k)) order.slice(order.indexOf(k) + 1).forEach((x) => (n[x] = ""));
    return n;
  }); };

  async function submit(e) {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      const r = await api("POST", "/journeys", {
        email: f.email.trim(), journey_date: f.date, leg1_train_no: f.leg1, leg2_train_no: f.leg2,
        destination_code: f.dest, transfer_profile: f.profile,
      });
      remember({ id: r.journey_id, leg1: f.leg1, leg2: f.leg2, date: f.date, dest: f.dest });
      location.hash = `#/journey/${r.journey_id}`;
    } catch (err) {
      setError(err.status === 400 ? err.message
        : err.status === 429 ? "Too many new email addresses today. Leave the email empty, use an address that is already confirmed, or try again tomorrow."
        : "Could not reach the service. Check your connection and try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="register">
      <section className="hero rise">
        <p className="eyebrow">Connection alerts for the fog season</p>
        <h1>Will you make your change at <em>Kanpur Central</em>?</h1>
        <p className="lede">
          Tell us your two trains. We watch the first one through the fog, work out the chance you miss the second,
          and email you <strong>before</strong> you reach Kanpur, with the next train you can still catch.
        </p>
        {replay?.as_of && (
          <p className="replay-clock" aria-live="polite">
            <span className={`dot ${replay.loop ? "on" : ""}`} aria-hidden="true" />
            Replay clock <b className="mono">{day(replay.as_of.slice(0, 10))} {hhmm(replay.as_of)} IST</b>
            {replay.loop
              ? <small>Moves 5 min every minute through the foggy morning of {day(replay.loop[0].slice(0, 10))}, <span className="nowrap">{hhmm(replay.loop[0])}–{hhmm(replay.loop[1])}</span>,
                  then starts again (in about {Math.max(1, Math.round((Date.parse(replay.loop[1]) - Date.parse(replay.as_of)) / 300000) + 1)} min).</small>
              : <small>Paused.</small>}
          </p>
        )}
      </section>

      {replay?.loop && (
        <section className="demo rise d1" aria-labelledby="demo-h">
          <div>
            <h2 id="demo-h">Just looking? Watch a real foggy morning.</h2>
            <p>
              On the morning of 22 Jan, train 12312 Netaji Express runs into dense fog on its way to Kanpur (due 13:45),
              where its passengers change to train 12488 at 14:15. One click fills in that journey; then follow it live.
            </p>
          </div>
          <button type="button" className="go demo-go" onClick={tryDemo}>Try the fog demo</button>
        </section>
      )}

      <form className="ticket rise d1" onSubmit={submit} noValidate={false}>
        <div className="ticket-head">
          <span>Journey</span><span className="perf" aria-hidden="true" /><span>Through CNB</span>
        </div>

        <fieldset className="step">
          <legend><b>1</b> When does your first train start its run?</legend>
          <label htmlFor="date">Date of train 1 (replay period 19 Jan – 7 Feb 2026)</label>
          <input id="date" type="date" required min={data?.replay.first} max={data?.replay.last} value={f.date}
                 onChange={(e) => set("date", e.target.value)} disabled={!data} />
          <p className="hint">Use the date on the ticket. An overnight train can reach Kanpur the next day.</p>
        </fieldset>

        <fieldset className="step" disabled={!f.date}>
          <legend><b>2</b> Train 1: arriving at Kanpur Central</legend>
          <label htmlFor="leg1">Train arriving at Kanpur</label>
          <select id="leg1" required value={f.leg1} onChange={(e) => set("leg1", e.target.value)}>
            <option value="">{f.date ? `${l1s.length} trains run that day — choose one` : "Choose a date first"}</option>
            {l1s.map((t) => <option key={t.train_no} value={t.train_no}>{t.train_no} {t.name} · arrives {at(t.cnb_arr_min)}</option>)}
          </select>
        </fieldset>

        <fieldset className="step" disabled={!leg1}>
          <legend><b>3</b> Train 2: leaving Kanpur Central</legend>
          <label htmlFor="leg2">Train you change to</label>
          <select id="leg2" required value={f.leg2} onChange={(e) => set("leg2", e.target.value)}>
            <option value="">{leg1 ? (l2s.length ? `${l2s.length} trains leave 10 min – 6 h later — choose one` : "No train leaves 10 min – 6 h after it") : "Choose train 1 first"}</option>
            {l2s.map(({ t, m }) => (
              <option key={t.train_no} value={t.train_no}>
                {t.train_no} {t.name} · leaves {clock(t.cnb_dep_min).time} · {slackText(m.slack)} to change
              </option>
            ))}
          </select>
          <label htmlFor="dest">Where you get off train 2</label>
          <select id="dest" required value={f.dest} onChange={(e) => set("dest", e.target.value)} disabled={!pick2}>
            <option value="">{pick2 ? "Choose your station" : "Choose train 2 first"}</option>
            {dests.map((s) => <option key={s.code} value={s.code}>{s.name} ({s.code})</option>)}
          </select>
        </fieldset>

        {pick2 && (
          <div className="route" aria-label="Your route">
            <div><span className="mono">{leg1.train_no}</span><small>arrives {at(leg1.cnb_arr_min)}</small></div>
            <div className="route-hub"><span>CNB</span><small>{slackText(pick2.m.slack)} to change</small></div>
            <div><span className="mono">{pick2.t.train_no}</span><small>leaves {clock(pick2.t.cnb_dep_min).time} · {day(addDays(pick2.m.d2, clock(pick2.t.cnb_dep_min).day))}</small></div>
            <div><span className="mono">{f.dest || "···"}</span><small>you get off</small></div>
          </div>
        )}

        <fieldset className="step">
          <legend><b>4</b> How fast can you change platforms?</legend>
          <div className="choices">
            {PROFILES.map(([v, name, note]) => (
              <label key={v} className={`choice ${f.profile === v ? "on" : ""}`}>
                <input type="radio" name="profile" value={v} checked={f.profile === v} onChange={() => set("profile", v)} />
                <span>{name}</span><small>{note}</small>
              </label>
            ))}
          </div>
          <label htmlFor="email">Email for alerts <span className="optional">(optional)</span></label>
          <input id="email" ref={email} type="email" autoComplete="email" placeholder="you@example.com" value={f.email}
                 onChange={(e) => setF((s) => ({ ...s, email: e.target.value }))} aria-describedby="email-hint" />
          <p className="hint" id="email-hint">
            Leave it empty to follow the journey on its page only. With an email, AWS first sends a one-time
            "Subscription Confirmation" email: click its link to get the alerts by email too.
          </p>
        </fieldset>

        {demo && (
          <p className="banner warn" role="status">
            Filled in with the fog demo: train 12312 starts its run on 21 Jan and is due at Kanpur at 13:45 on 22 Jan.
            Add an email if you like, then press <b>Watch this connection</b>.
          </p>
        )}

        <div aria-live="assertive">{error && <p className="banner bad" role="alert">{error}</p>}</div>
        <button className="go" type="submit" disabled={busy || !f.dest}>
          {busy ? "Checking your journey…" : "Watch this connection"}
        </button>
        {!f.dest && !busy && <p className="hint go-hint">Pick your trains in steps 1–3 to turn this on.</p>}
      </form>

      {mine.length > 0 && (
        <section className="mine rise d2" aria-labelledby="mine-h">
          <h2 id="mine-h">Your journeys</h2>
          <ul>
            {mine.map((j) => (
              <li key={j.id}>
                <a href={`#/journey/${j.id}`}>
                  <span className="mono">{j.leg1} → CNB → {j.leg2}</span>
                  <small>to {j.dest} · train 1 starts {day(j.date)}</small>
                </a>
              </li>
            ))}
          </ul>
        </section>
      )}

      <section className="how rise d3" aria-labelledby="how-h">
        <h2 id="how-h">How it works</h2>
        <ol>
          <li><b>Every 5 minutes</b> we read the latest station reports for your first train.</li>
          <li><b>Our model</b> predicts its delay at Kanpur as a range, using fog and visibility along its route.</li>
          <li><b>We simulate</b> the platform change thousands of times to get your chance of missing train 2.</li>
          <li><b>You get an email</b> when the risk crosses {data ? Math.round(data.theta_alert * 100) : 60}%, when it clears, and if the connection is lost, always with a plan B.</li>
        </ol>
      </section>
    </div>
  );
}
