import { hhmm } from "./time.js";

const pct = (p) => `${Math.round(p * 100)}%`;

// "96% chance of missing, up from 82% an hour ago": the chart's text equivalent (12 ticks = 1 replay hour).
export function summary(h) {
  if (!h.length) return "No checks yet.";
  const last = h[h.length - 1];
  if (h.length < 2) return `${pct(last.p_miss)} chance of missing at the first check.`;
  const back = h.length > 12 ? h[h.length - 13] : h[0];
  const when = h.length > 12 ? "an hour ago" : `at ${hhmm(back.as_of)}`;
  const d = Math.round(last.p_miss * 100) - Math.round(back.p_miss * 100);
  const change = d === 0 ? "the same as" : `${d > 0 ? "up" : "down"} from ${pct(back.p_miss)}`;
  return `${pct(last.p_miss)} chance of missing, ${change} ${when}.`;
}

export default function Chart({ history, theta }) {
  const W = 640, H = 220, L = 44, R = 14, T = 14, B = 30;
  const n = history.length;
  if (n < 2) return <p className="chart-empty">The risk chart appears after the second check.</p>;
  const x = (i) => L + (i * (W - L - R)) / (n - 1);
  const y = (p) => T + (1 - p) * (H - T - B);
  const pts = history.map((h, i) => `${x(i).toFixed(1)},${y(h.p_miss).toFixed(1)}`);
  const line = `M${pts.join("L")}`;
  const area = `${line}L${x(n - 1)},${H - B}L${L},${H - B}Z`;
  const last = history[n - 1];
  const ticks = [0, Math.floor((n - 1) / 2), n - 1];
  const hot = last.p_miss >= theta;

  return (
    <figure className="chart">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`Chance of missing over time. ${summary(history)}`}>
        <defs>
          <linearGradient id="fill" x1="0" x2="0" y1="0" y2="1">
            <stop offset="0" stopColor={hot ? "var(--red)" : "var(--amber)"} stopOpacity="0.35" />
            <stop offset="1" stopColor={hot ? "var(--red)" : "var(--amber)"} stopOpacity="0" />
          </linearGradient>
        </defs>
        {[0, 0.5, 1].map((p) => (
          <g key={p}>
            <line x1={L} x2={W - R} y1={y(p)} y2={y(p)} className="grid" />
            <text x={L - 8} y={y(p) + 4} className="axis" textAnchor="end">{p * 100}%</text>
          </g>
        ))}
        <rect x={L} y={T} width={W - L - R} height={y(theta) - T} className="danger-zone" />
        <line x1={L} x2={W - R} y1={y(theta)} y2={y(theta)} className="alert-line" />
        <text x={W - R} y={y(theta) - 6} className="alert-label" textAnchor="end">alert line {Math.round(theta * 100)}%</text>
        <path d={area} fill="url(#fill)" />
        <path d={line} className={`trace ${hot ? "hot" : ""}`} />
        <circle cx={x(n - 1)} cy={y(last.p_miss)} r="9" className={`pulse ${hot ? "hot" : ""}`} />
        <circle cx={x(n - 1)} cy={y(last.p_miss)} r="4.5" className={`dot ${hot ? "hot" : ""}`} />
        {ticks.map((i) => (
          <text key={i} x={x(i)} y={H - 8} className="axis" textAnchor={i === 0 ? "start" : i === n - 1 ? "end" : "middle"}>
            {hhmm(history[i].as_of)}
          </text>
        ))}
      </svg>
      <figcaption>{summary(history)}</figcaption>
    </figure>
  );
}
