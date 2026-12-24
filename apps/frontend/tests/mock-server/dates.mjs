/** Dates of model times, for models with `time.origin`. */
const FIXED = { second: 1, minute: 60, hour: 3600, day: 86_400, week: 604_800 };
const MONTHS = { month: 1, quarter: 3, year: 12 };

export function datesOf({ origin, unit = "" }, values) {
  const name = unit.replace(/s$/, "");
  if (!origin || !(name in FIXED || name in MONTHS)) return null;
  const start = new Date(`${origin.slice(0, 10)}T00:00:00Z`).getTime();
  const month = (count) => {
    const date = new Date(start);
    const last = new Date(Date.UTC(date.getUTCFullYear(), date.getUTCMonth() + count + 1, 0)).getUTCDate();
    return Date.UTC(date.getUTCFullYear(), date.getUTCMonth() + count, Math.min(date.getUTCDate(), last));
  };
  const at = (value) => {
    if (name in FIXED) return start + value * FIXED[name] * 1000;
    const count = value * MONTHS[name];
    const whole = Math.floor(count);
    return month(whole) + (count - whole) * (month(whole + 1) - month(whole));
  };
  return values.map((value) => {
    const text = new Date(Math.round(at(value) / 60_000) * 60_000).toISOString();
    return text.slice(11, 16) === "00:00" ? text.slice(0, 10) : text.slice(0, 16);
  });
}

/** Model time of an ISO date, or the number itself; good enough for units of fixed length. */
export function timeOf(value, { origin, unit = "" }) {
  if (typeof value === "number") return value;
  const days = (new Date(`${value.slice(0, 10)}T00:00:00Z`) - new Date(`${origin.slice(0, 10)}T00:00:00Z`)) / 86_400_000;
  return (days * 86_400) / (FIXED[unit.replace(/s$/, "")] ?? (MONTHS[unit.replace(/s$/, "")] ?? 1) * 30.44 * 86_400);
}
