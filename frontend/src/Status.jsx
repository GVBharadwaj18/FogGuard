import { useCallback, useEffect, useState } from "react";
import { api, forget } from "./api.js";
import Chart from "./Chart.jsx";
import { day, hhmm, later } from "./time.js";

const POLL_MS = 10_000;
const IRCTC = "https://www.irctc.co.in/nget/train-search";

// "2 h 45 min later than your booked train", from two ISO times
function delayText(alt, booked) {
  if (!alt || !booked) return null;
  const m = Math.round((Date.parse(alt) - Date.parse(booked)) / 60000);
  if (m <= 0) return "no later than your booked train";
  return `${m >= 60 ? `${Math.floor(m / 60)} h ` : ""}${m % 60 ? `${m % 60} min ` : ""}after your booked train`;
}
const END = {
  CONNECTED: ["good", "Connected", "You made your change at Kanpur Central."],
  MISSED: ["bad", "Missed", "You will most likely miss train 2. Take plan B."],
  EXPIRED: ["muted", "Expired", "Monitoring ended: the journey is over."],
  CANCELLED: ["muted", "Cancelled", "You stopped watching this journey."],
};

function verdict(j, theta) {
  if (j.state === "ENDED") return END[j.end_reason] ?? END.EXPIRED;
  if (j.p_miss === null) return ["wait", "Waiting", "Waiting for the first check. It runs on the next replay tick."];
  // An alert needs 2 checks in a row past the line (config/params.json policy), so one high check is "rising", not "at risk"
  if (j.state === "AT_RISK") {
    return j.p_miss < 0.2 ? ["warn", "Improving", "The risk has dropped. If the next check agrees, we tell you it is safe again."]
      : ["bad", "At risk", "Your change is at risk. Read plan B now."];
  }
  if (j.p_miss >= theta) return ["bad", "Risk rising", "The risk is high. If the next check agrees, we alert you with a plan B."];
  return j.p_miss >= 0.2 ? ["warn", "Some risk", "You should make it, but keep an eye on this."]
    : ["good", "On track", "You should make your change comfortably."];
}

function Expected({ leg }) {
  const d = leg.delay_min;
  if (!d) return <span className="muted-text">No estimate yet</span>;
  const at = (m) => { const t = later(leg.sched_cnb, m); return `${t.time}${t.day ? ` +${t.day}d` : ""}`; };
  const late = Math.round(d.q50);
  if (leg.reported_at_cnb) {
    return <><span className="mono big">{at(d.q50)}</span><small>{late > 0 ? `actually ${late} min late` : "on time"} · reported</small></>;
  }
  return (
    <>
      <span className="mono big">{at(d.q50)}</span>
      <small>{late > 0 ? `about ${late} min late` : "about on time"} · likely {at(d.q10)}–{at(d.q90)}</small>
    </>
  );
}

// Plain-words reason for the verdict, fetched again whenever the replay time moves (the server caches it per time)
function Why({ id, asOf }) {
  const [x, setX] = useState(null);
  useEffect(() => {
    if (!asOf) return undefined;
    let live = true;
    api("GET", `/journeys/${id}/explain`).then((r) => live && setX(r), () => live && setX(null));
    return () => { live = false; };
  }, [id, asOf]);
  if (!x) return null;
  return (
    <section className="panel why rise d1" aria-labelledby="why-h">
      <h2 id="why-h">Why</h2>
      <p>{x.text}</p>
      <small className="muted-text">
        {x.source === "bedrock" ? "Worded by Amazon Bedrock from the facts on this page. Every number comes from our model." : "Built from the facts on this page."}
      </small>
    </section>
  );
}

export default function Status({ id, data }) {
  const [j, setJ] = useState(null);
  const [err, setErr] = useState(null);
  const [checked, setChecked] = useState(null);
  const [gone, setGone] = useState(false);
  const theta = data?.theta_alert ?? 0.6;

  const load = useCallback(async () => {
    try {
      setJ(await api("GET", `/journeys/${id}`));
      setErr(null);
      setChecked(new Date());
    } catch (e) {
      if (e.status === 404) { forget(id); setGone(true); } else setErr(e.message);
    }
  }, [id]);

  useEffect(() => { setJ(null); setGone(false); load(); }, [load]);
  useEffect(() => {
    if (gone || j?.state === "ENDED") return undefined;
    const t = setInterval(load, POLL_MS);
    return () => clearInterval(t);
  }, [load, gone, j?.state]);

  async function restart() {
    try { await api("POST", `/journeys/${id}/restart`); await load(); } catch (e) { setErr(e.message); }
  }

  async function cancel() {
    if (!confirm("Stop watching this journey? You won't get any more alerts for it.")) return;
    try { await api("DELETE", `/journeys/${id}`); await load(); } catch (e) { setErr(e.message); }
  }

  if (gone) {
    return (
      <section className="panel rise">
        <h1 className="h-sm">Journey not found</h1>
        <p>It may have been registered in another browser: each browser can only see its own journeys.</p>
        <a className="go link" href="#/">Register a journey</a>
      </section>
    );
  }
  if (!j) {
    return <section className="panel rise" aria-busy="true"><p className="loading">{err ? `Could not load the journey: ${err}` : "Loading your journey…"}</p></section>;
  }

  const [tone, badge, line] = verdict(j, theta);
  const alts = j.alternatives ?? (j.plan_b ? [j.plan_b] : []);
  const ended = j.state === "ENDED";
  const pNow = j.p_miss === null ? null : Math.round(j.p_miss * 100);

  return (
    <div className="status">
      <a className="back" href="#/">← Register another journey</a>

      <section className={`board tone-${tone} rise`} aria-labelledby="verdict">
        <div className="board-route mono" aria-label="Route">
          <span>{j.leg1.train_no}</span><i aria-hidden="true">→</i><span className="hub">CNB</span><i aria-hidden="true">→</i>
          <span>{j.leg2.train_no}</span><i aria-hidden="true">→</i><span>{j.destination_code}</span>
        </div>
        <div className="board-main">
          <div className="readout" aria-live="polite">
            <span className="readout-num">{pNow === null ? "--" : pNow}<small>%</small></span>
            <span className="readout-label">chance of missing train 2</span>
          </div>
          <div className="verdict">
            <span className={`badge tone-${tone}`}>{badge}</span>
            <h1 id="verdict">{line}</h1>
            <p className="asof">
              {j.as_of ? <>Replay time <b className="mono">{day(j.as_of.slice(0, 10))} {hhmm(j.as_of)} IST</b></> : "No check yet"}
              {checked && !ended && <> · page checks every 10 s</>}
            </p>
            <p className="key" aria-label="What the colours mean">
              <span className="k-good">On track: under 20%</span>
              <span className="k-warn">Some risk: 20–{Math.round(theta * 100)}%</span>
              <span className="k-bad">Likely to miss: {Math.round(theta * 100)}% and up</span>
            </p>
            {err && <p className="stale" role="status">Last updated {checked?.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit" })}. Retrying… ({err})</p>}
          </div>
        </div>
      </section>

      {j.clock && j.as_of && j.clock < j.as_of && (
        <p className="banner warn rise d1" role="note">
          <b>The demo replay has started again.</b> This page shows how the journey went last time.{" "}
          <button type="button" className="link-button" onClick={restart}>Follow it again from the start</button>
        </p>
      )}
      {j.email === "pending" && !ended && (
        <p className="banner warn rise d1" role="note">
          <b>Confirm your email.</b> Open the email from AWS Notifications titled "Subscription Confirmation" and click
          its link. Until then, alerts appear only on this page, under "Alerts".
        </p>
      )}
      {j.email === "none" && !ended && (
        <p className="banner rise d1" role="note">No email given: every alert appears on this page, under "Alerts".</p>
      )}
      {j.email === "unsubscribed" && (
        <p className="banner warn rise d1" role="note">This address unsubscribed from alerts. Register the journey again to subscribe it again.</p>
      )}

      <Why id={id} asOf={j.as_of} />

      <div className="grid2">
        <section className="panel rise d1" aria-labelledby="chart-h">
          <h2 id="chart-h">Risk over time</h2>
          <Chart history={j.p_miss_history} theta={theta} />
        </section>

        <section className={`panel planb rise d2 ${j.plan_b ? "" : "empty"}`} aria-labelledby="planb-h">
          <h2 id="planb-h">Plan B</h2>
          {j.plan_b ? (
            <>
              <p className="mono planb-train">{j.plan_b.train_no}</p>
              <p className="planb-name">{j.plan_b.name}</p>
              <p>Leaves Kanpur Central at <b className="mono">{hhmm(j.plan_b.sched_cnb_dep)} IST</b></p>
              {alts[0]?.sched_dest && (
                <p>Reaches {j.destination_code} at <b className="mono">{hhmm(alts[0].sched_dest)}</b>
                  <small className="muted-text"> · {delayText(alts[0].sched_dest, j.leg2.sched_dest)}</small></p>
              )}
              <p className="planb-odds"><b>{Math.round(j.plan_b.p_make * 100)}%</b> chance you can catch it</p>
              {alts.length > 1 && (
                <>
                  <h3 className="alts-h">Other trains you can catch</h3>
                  <ul className="alts">
                    {alts.slice(1).map((a) => (
                      <li key={a.train_no}>
                        <span className="mono alt-no">{a.train_no}</span>
                        <span className="alt-name">{a.name}</span>
                        <span className="alt-odds">{Math.round(a.p_make * 100)}%<small> catch</small></span>
                        <span className="alt-times">
                          leaves <b className="mono">{hhmm(a.sched_cnb_dep)}</b>
                          {a.sched_dest && <> · reaches {j.destination_code} <b className="mono">{hhmm(a.sched_dest)}</b></>}
                        </span>
                      </li>
                    ))}
                  </ul>
                </>
              )}
              <a className="book" href={IRCTC} target="_blank" rel="noopener noreferrer">
                Check fares and book on <span className="nowrap">IRCTC <span aria-hidden="true">↗</span></span><span className="sr-only"> (opens in a new tab)</span>
              </a>
              <p className="hint">Fares and seats are live on IRCTC. This replay is from Jan 2026, so these trains show how the alert works; in real use you would book here.</p>
            </>
          ) : (
            <p>{j.end_reason === "MISSED" || j.state === "AT_RISK" ? "No reliable later train within 6 hours."
              : ended ? "Not needed."
              : j.p_miss !== null && j.p_miss >= theta ? "We look for the next train you can catch as soon as the risk is confirmed."
              : "Not needed yet. If the risk rises we suggest the next train you can still catch."}</p>
          )}
        </section>
      </div>

      <section className="panel rise d2" aria-labelledby="trains-h">
        <h2 id="trains-h">Your trains at Kanpur Central</h2>
        <table className="departures">
          <thead>
            <tr><th scope="col">Train</th><th scope="col">At CNB</th><th scope="col">Timetable</th><th scope="col">Expected</th></tr>
          </thead>
          <tbody>
            {[["leg1", "arrives"], ["leg2", "leaves"]].map(([k, verb]) => (
              <tr key={k}>
                <td><span className="mono big">{j[k].train_no}</span><small>{j[k].name || "—"}</small></td>
                <td>{verb}</td>
                <td><span className="mono big">{hhmm(j[k].sched_cnb)}</span><small>{day(j[k].sched_cnb.slice(0, 10))}</small></td>
                <td className="expected"><Expected leg={j[k]} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="panel rise d3" aria-labelledby="mail-h">
        <h2 id="mail-h">Alerts</h2>
        {j.notifications.length ? (
          <ol className="timeline">
            {j.notifications.map((n, i) => (
              <li key={i} className={`k-${n.kind}`}>
                <span className="mono">{hhmm(n.created_at)}</span>
                <b>{{ AT_RISK: "At risk", RECOVERED: "Safe again", MISSED: "Missed connection" }[n.kind] ?? n.kind}</b>
                <small>{{ SENT: "emailed", NO_EMAIL: "shown here only" }[n.status] ?? "sending…"}</small>
                {n.message && (
                  <details>
                    <summary>Read the alert</summary>
                    <pre>{n.message}</pre>
                  </details>
                )}
              </li>
            ))}
          </ol>
        ) : (
          <p className="muted-text">None yet. We alert you only when something changes, so silence is good news.</p>
        )}
      </section>

      {!ended && (
        <button type="button" className="ghost rise d3" onClick={cancel}>Stop watching this journey</button>
      )}
    </div>
  );
}
