import { useEffect, useState } from "react";
import { MOCK } from "./api.js";
import Register from "./Register.jsx";
import Status from "./Status.jsx";

// Hash routes (no server rewrites needed on CloudFront): #/ register, #/journey/<id> status.
const route = () => location.hash.match(/^#\/journey\/([\w-]+)/)?.[1] ?? null;

export default function App() {
  const [id, setId] = useState(route);
  const [data, setData] = useState(null);
  const [loadError, setLoadError] = useState(false);

  useEffect(() => {
    const f = () => { setId(route()); window.scrollTo(0, 0); };
    addEventListener("hashchange", f);
    return () => removeEventListener("hashchange", f);
  }, []);
  useEffect(() => {
    fetch(`${import.meta.env.BASE_URL}trains.json`).then((r) => r.json()).then(setData).catch(() => setLoadError(true));
  }, []);

  return (
    <>
      <div className="fog" aria-hidden="true"><span /><span /><span /></div>
      <a className="skip" href="#main">Skip to content</a>
      <header className="masthead">
        <a href="#/" className="brand" aria-label="Fog Mode, home">
          <span className="brand-dot" aria-hidden="true" />
          <span className="brand-name">Fog Mode</span>
        </a>
        <div className="station" aria-label="Station">
          <span className="station-code">CNB</span>
          <span className="station-name">Kanpur Central</span>
        </div>
      </header>
      <main id="main">
        {loadError && <p className="banner bad" role="alert">Could not load the train list. Reload the page to try again.</p>}
        {id ? <Status id={id} data={data} /> : <Register data={data} />}
      </main>
      <footer className="foot">
        <p>
          A replay of real recorded Indian Railways reports, 19 Jan – 7 Feb 2026: not live running status.
          Delay ranges come from our own model; weather from Open-Meteo. All times IST.
        </p>
        {MOCK && <p className="mock-flag">Sample data mode</p>}
      </footer>
    </>
  );
}
