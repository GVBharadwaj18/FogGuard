// The register form's dropdown rules. They mirror functions/journey_api/app.py validate(), so the form only offers
// journeys the API accepts. Pure functions: tested by rules.test.js (npm test).

export function addDays(date, k) {
  const d = new Date(`${date}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + k);
  return d.toISOString().slice(0, 10);
}

// Minutes after midnight of a journey date -> "HH:MM", plus how many days later it is.
export function clock(min) {
  const day = Math.floor(min / 1440);
  const t = Math.round(min - day * 1440);
  return { time: `${String(Math.floor(t / 60)).padStart(2, "0")}:${String(t % 60).padStart(2, "0")}`, day };
}

export function leg1Options(data, date) {
  return data.trains.filter((t) => t.cnb_arr_min !== null && t.run_dates.includes(date))
    .sort((a, b) => a.cnb_arr_min - b.cnb_arr_min);
}

// The leg-2 run the API would pick: the first day offset (+1, 0, -1, -2, as the API searches) whose departure from CNB
// is 10 min - 6 h after leg 1 arrives. Returns {d2, slack} or null.
export function leg2Match(data, leg1, t, date) {
  if (!leg1 || t.train_no === leg1.train_no || t.cnb_dep_min === null) return null;
  for (const k of [1, 0, -1, -2]) {
    const d2 = addDays(date, k);
    const slack = k * 1440 + t.cnb_dep_min - leg1.cnb_arr_min;
    if (t.run_dates.includes(d2) && slack >= data.min_slack_min && slack <= data.max_slack_min) return { d2, slack };
  }
  return null;
}

export function leg2Options(data, leg1, date) {
  return data.trains.map((t) => ({ t, m: leg2Match(data, leg1, t, date) })).filter((o) => o.m)
    .sort((a, b) => a.m.slack - b.m.slack);
}

export function slackText(min) {
  const h = Math.floor(min / 60), m = Math.round(min % 60);
  return h ? `${h} h ${String(m).padStart(2, "0")} min` : `${m} min`;
}
