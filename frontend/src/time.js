// The API sends IST times like "2026-01-22T13:45:00+05:30". Never pass them through new Date() for display, or the
// browser shows them in the viewer's timezone: cut the string instead.
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

export const hhmm = (iso) => (iso ? iso.slice(11, 16) : "--:--");
export const day = (date) => (date ? `${Number(date.slice(8, 10))} ${MONTHS[Number(date.slice(5, 7)) - 1]}` : "");

// An IST time plus some minutes, as "HH:MM" and the number of days later ("+1").
export function later(iso, minutes) {
  const t = Number(iso.slice(11, 13)) * 60 + Number(iso.slice(14, 16)) + Math.round(minutes);
  const d = Math.floor(t / 1440), m = t - d * 1440;
  return { time: `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`, day: d };
}
