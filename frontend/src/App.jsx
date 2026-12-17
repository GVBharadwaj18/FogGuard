import React, { useState } from "react";

const SAMPLE_CORRIDOR_STATIONS = [
  "NDLS", "GZB", "ALJN", "TDL", "ETW", "CNB", "LKO", "PRYJ", "DDU", "PNBE", "AGC", "VGLJ"
];

export default function App() {
  const [journey, setJourney] = useState({
    fromStation: "NDLS",
    interchange: "CNB",
    destination: "LKO",
    profile: "STANDARD",
  });

  return (
    <main style={{ fontFamily: "system-ui, sans-serif", maxWidth: 960, margin: "2rem auto", padding: "0 1rem" }}>
      <h1>FogGuard AI / Fog Mode</h1>
      <p>Proactive connection-risk monitoring under Indian Railways winter fog and patchy telemetry.</p>

      <section style={{ border: "1px solid #ddd", borderRadius: 8, padding: "1rem", marginBottom: "1rem" }}>
        <h2>1. Enter Two-Leg Journey</h2>
        <div style={{ display: "flex", gap: "1rem", flexWrap: "wrap" }}>
          <label>
            Origin:
            <select value={journey.fromStation} onChange={(e) => setJourney({ ...journey, fromStation: e.target.value })}>
              {SAMPLE_CORRIDOR_STATIONS.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
          </label>
          <label>
            Interchange:
            <select value={journey.interchange} onChange={(e) => setJourney({ ...journey, interchange: e.target.value })}>
              {SAMPLE_CORRIDOR_STATIONS.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
          </label>
          <label>
            Destination:
            <select value={journey.destination} onChange={(e) => setJourney({ ...journey, destination: e.target.value })}>
              {SAMPLE_CORRIDOR_STATIONS.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
          </label>
          <label>
            Transfer Profile:
            <select value={journey.profile} onChange={(e) => setJourney({ ...journey, profile: e.target.value })}>
              <option value="FAST">FAST</option>
              <option value="STANDARD">STANDARD</option>
              <option value="STEP_FREE">STEP_FREE</option>
            </select>
          </label>
        </div>
      </section>

      <section style={{ border: "1px solid #ddd", borderRadius: 8, padding: "1rem" }}>
        <h2>2. Connection Risk & Plan B Panel (Stub)</h2>
        <p>Connect to JourneyApiFn (<code>GET /journeys/&#123;id&#125;</code>) to stream <code>p_miss</code>, fog visibility, Bedrock explanation, and Plan B candidates.</p>
      </section>
    </main>
  );
}
