const SUFFIXES: [number, string][] = [
  [1e12, "T"],
  [1e9, "B"],
  [1e6, "M"],
  [1e3, "K"],
];

function trimZeros(text: string): string {
  return text.includes(".") ? text.replace(/\.?0+$/, "") : text;
}

/** Four significant digits, thousands separators, and exponents only at the extremes. */
export function formatNumber(value: number | null | undefined, digits = 4): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "–";
  if (value === 0) return "0";
  const size = Math.abs(value);
  if (size >= 1e15 || size < 1e-4) return minus(trimExponent(value.toExponential(2)));
  // Negative below 0.1, so that small numbers keep the same count of significant digits.
  const integerDigits = Math.floor(Math.log10(size)) + 1;
  const maximumFractionDigits = Math.min(20, Math.max(0, digits - integerDigits));
  return minus(new Intl.NumberFormat("en-US", { maximumFractionDigits }).format(value));
}

/** Short form for axes and diagram labels: 12.9K, 4.2M. */
export function formatCompact(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "–";
  const size = Math.abs(value);
  if (size < 1e4 || size >= 1e15) return formatNumber(value, 3);
  for (const [scale, suffix] of SUFFIXES) {
    // 999,950 rounds up to the next suffix rather than showing 1000K.
    if (size >= scale * 0.99995) return minus(trimZeros((value / scale).toPrecision(3)) + suffix);
  }
  return formatNumber(value, 3);
}

function trimExponent(text: string): string {
  const [mantissa = "", exponent = ""] = text.split("e");
  return `${trimZeros(mantissa)}e${exponent.replace("+", "")}`;
}

function minus(text: string): string {
  return text.replace("-", "\u2212");
}

export function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms)) return "–";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  const seconds = ms / 1000;
  if (seconds < 59.95) return `${seconds.toFixed(1)} s`;
  const total = Math.round(seconds);
  return `${Math.floor(total / 60)} min ${total % 60} s`;
}

export function formatPercent(fraction: number): string {
  return `${Math.round(Math.min(1, Math.max(0, fraction)) * 100)}%`;
}

/** A relative change with its sign, which may be below -100% or above 100%. */
export function formatChange(fraction: number): string {
  const percent = Math.round(fraction * 100);
  return minus(`${percent > 0 ? "+" : ""}${percent === 0 ? 0 : percent}%`);
}

export function formatRelativeTime(iso: string, now: number): string {
  const then = Date.parse(iso);
  if (Number.isNaN(then)) return "";
  const seconds = Math.max(0, Math.round((now - then) / 1000));
  if (seconds < 45) return "just now";
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  const days = Math.round(hours / 24);
  if (days < 30) return days === 1 ? "yesterday" : `${days} days ago`;
  return new Date(then).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}

export function plural(count: number, singular: string, many = `${singular}s`): string {
  return `${count} ${count === 1 ? singular : many}`;
}
