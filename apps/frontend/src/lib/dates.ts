import type { ResultBase } from "./api";
import { formatNumber } from "./format";

/**
 * Dates for model time. Time stays a number everywhere; a calendar only translates it for people.
 * Moments are milliseconds since 1970, read and written as UTC, because model dates have no time zone.
 */
export type Calendar = {
  stampAt: (time: number) => number;
  /** The inverse of `stampAt`. */
  timeAt: (stamp: number) => number;
  /** Points of the result are less than a day apart, so that a date alone does not tell them apart. */
  fine: boolean;
};

const SECOND = 1000;
const MINUTE = 60 * SECOND;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;
const FIXED: Record<string, number> = { second: SECOND, minute: MINUTE, hour: HOUR, day: DAY, week: 7 * DAY };
const MONTHS: Record<string, number> = { month: 1, quarter: 3, year: 12 };
const SHORT: Record<string, string> = { s: "second", min: "minute", h: "hour", d: "day", yr: "year" };
export const CALENDAR_UNITS = [...Object.keys(FIXED), ...Object.keys(MONTHS)];

/** `days` -> `day`, as the engine reads units; null if the unit has no place in a calendar. */
export function calendarUnit(unit: string): string | null {
  const text = unit.trim().toLowerCase();
  const name = SHORT[text] ?? text;
  return [name, name.replace(/s$/, "")].find((candidate) => CALENDAR_UNITS.includes(candidate)) ?? null;
}

/** An ISO date, with or without a time, as a stamp; null for anything else. */
export function parseDate(text: string): number | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?)?$/.exec(text.trim());
  if (!match) return null;
  const [year, month, day, hour, minute, second] = match.slice(1).map((part) => Number(part ?? 0)) as [number, number, number, number, number, number];
  const stamp = utc(year, month - 1, day, hour, minute, second);
  const date = new Date(stamp);
  // 31 February would silently become 3 March.
  return date.getUTCMonth() === month - 1 && date.getUTCDate() === day && hour < 24 && minute < 60 && second < 60 ? stamp : null;
}

/** `Date.UTC` takes the years 0 to 99 for 1900 to 1999. */
function utc(year: number, month: number, day = 1, hour = 0, minute = 0, second = 0): number {
  const date = new Date(0);
  date.setUTCFullYear(year, month, day);
  date.setUTCHours(hour, minute, second);
  return date.getTime();
}

/** Position between two neighbours of an ascending list; outside of it, the nearest stretch goes on. */
function along(from: readonly number[], to: readonly number[], value: number): number {
  const last = from.length - 1;
  if (last === 0) return to[0]!;
  let index = from.findIndex((item) => item > value) - 1;
  if (index === -2) index = last - 1;
  index = Math.min(last - 1, Math.max(0, index));
  const span = from[index + 1]! - from[index]! || 1;
  return to[index]! + ((value - from[index]!) / span) * (to[index + 1]! - to[index]!);
}

/** The calendar of a result, which gives a date for each of its times; null without dates. */
export function calendarOf({ values, dates }: Pick<ResultBase["time"], "values"> & { dates?: string[] | null }): Calendar | null {
  if (!dates || dates.length === 0 || dates.length !== values.length) return null;
  const stamps = dates.map(parseDate);
  if (stamps.some((stamp) => stamp === null)) return null;
  const known = stamps as number[];
  return {
    stampAt: (time) => along(values, known, time),
    timeAt: (stamp) => along(known, values, stamp),
    fine: known.length > 1 && (known.at(-1)! - known[0]!) / (known.length - 1) < 0.95 * DAY,
  };
}

/** The calendar of a model before it runs, by the same rules as the engine. */
export function calendarFrom({ origin, unit, step }: { origin: string | null; unit: string; step: number }): Calendar | null {
  const start = origin === null ? null : parseDate(origin);
  const name = calendarUnit(unit);
  if (start === null || name === null) return null;
  const length = FIXED[name];
  if (length !== undefined) {
    return { stampAt: (time) => start + time * length, timeAt: (stamp) => (stamp - start) / length, fine: step * length < 0.95 * DAY };
  }
  const months = MONTHS[name]!;
  const at = (count: number) => addMonths(start, count);
  return {
    stampAt: (time) => {
      const whole = Math.floor(time * months);
      return at(whole) + (time * months - whole) * (at(whole + 1) - at(whole));
    },
    timeAt: (stamp) => {
      const [from, to] = [new Date(start), new Date(stamp)];
      let whole = (to.getUTCFullYear() - from.getUTCFullYear()) * 12 + to.getUTCMonth() - from.getUTCMonth();
      while (at(whole) > stamp) whole -= 1;
      while (at(whole + 1) <= stamp) whole += 1;
      return (whole + (stamp - at(whole)) / (at(whole + 1) - at(whole))) / months;
    },
    fine: step * months * 30 < 0.95,
  };
}

/** The same day of a later month, or the last day of a shorter one. */
function addMonths(start: number, count: number): number {
  const date = new Date(start);
  const [year, month] = [date.getUTCFullYear(), date.getUTCMonth() + count];
  const last = new Date(utc(year, month + 1, 0)).getUTCDate();
  return utc(year, month, Math.min(date.getUTCDate(), last), date.getUTCHours(), date.getUTCMinutes(), date.getUTCSeconds());
}

const NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const two = (value: number) => String(value).padStart(2, "0");
const clock = (date: Date) => `${two(date.getUTCHours())}:${two(date.getUTCMinutes())}`;

/** "5 Mar 2020", which no reader can take for the third of May; with the time of day if asked. */
export function formatDate(stamp: number, withTime = false): string {
  const date = new Date(stamp + (withTime ? MINUTE / 2 : 0));
  if (Number.isNaN(date.getTime())) return "–";
  const day = `${date.getUTCDate()} ${NAMES[date.getUTCMonth()]} ${date.getUTCFullYear()}`;
  return withTime ? `${day}, ${clock(date)}` : day;
}

/** The date of a model time, as short as the distance of the points allows. */
export const dateLabel = (calendar: Calendar, time: number): string => formatDate(calendar.stampAt(time), calendar.fine);

type Step = { unit: "minute" | "day" | "month"; size: number };
const STEPS: Step[] = [
  ...[1, 5, 15, 30, 60, 180, 360, 720].map((size) => ({ unit: "minute" as const, size })),
  ...[1, 2, 7, 14].map((size) => ({ unit: "day" as const, size })),
  ...[1, 3, 6, 12, 24, 60, 120, 240, 600, 1200].map((size) => ({ unit: "month" as const, size })),
];
const lengthOf = ({ unit, size }: Step) => size * { minute: MINUTE, day: DAY, month: 30.44 * DAY }[unit];

export type DateTick = { time: number; label: string };

/** Round moments of the calendar between two model times: starts of months, years, days or hours. */
export function dateTicks(calendar: Calendar, from: number, to: number, count = 6): DateTick[] {
  const [start, stop] = [calendar.stampAt(from), calendar.stampAt(to)];
  if (!(stop > start)) return [{ time: from, label: formatDate(start, calendar.fine) }];
  const step = STEPS.find((item) => (stop - start) / lengthOf(item) <= count) ?? STEPS.at(-1)!;
  const stamps = stampsOf(step, start, stop);
  return stamps.map((stamp, index) => ({ time: calendar.timeAt(stamp), label: tickLabel(stamp, step, stamps[index - 1]) }));
}

function stampsOf({ unit, size }: Step, start: number, stop: number): number[] {
  const stamps: number[] = [];
  if (unit === "month") {
    const first = new Date(start);
    const month = first.getUTCFullYear() * 12 + first.getUTCMonth();
    for (let at = Math.floor(month / size) * size; ; at += size) {
      const stamp = utc(Math.floor(at / 12), at % 12);
      if (stamp > stop) return stamps;
      if (stamp >= start) stamps.push(stamp);
    }
  }
  const length = lengthOf({ unit, size });
  // Weeks start on Monday; day 0 of the count was a Thursday.
  const shift = unit === "day" && size >= 7 ? 4 * DAY : 0;
  for (let stamp = Math.ceil((start - shift) / length) * length + shift; stamp <= stop; stamp += length) stamps.push(stamp);
  return stamps;
}

/** Only what changed since the tick before: the year is named once, not under every month. */
function tickLabel(stamp: number, { unit, size }: Step, before: number | undefined): string {
  const date = new Date(stamp);
  const earlier = before === undefined ? null : new Date(before);
  const newYear = earlier === null || earlier.getUTCFullYear() !== date.getUTCFullYear();
  const year = date.getUTCFullYear();
  if (unit === "month") {
    if (size >= 12) return String(year);
    return newYear ? `${NAMES[date.getUTCMonth()]} ${year}` : NAMES[date.getUTCMonth()]!;
  }
  const day = `${date.getUTCDate()} ${NAMES[date.getUTCMonth()]}`;
  if (unit === "day") return newYear ? `${day} ${year}` : day;
  const newDay = earlier === null || earlier.getUTCDate() !== date.getUTCDate();
  return newDay ? `${day}, ${clock(date)}` : clock(date);
}

/** Heading of a moment in tooltips: the date, and the number that the model counts with. */
export function timeTitle(time: number | undefined, unit: string, calendar: Calendar | null): string {
  if (!calendar || time === undefined) return `${formatNumber(time)} ${unit}`.trim();
  return `${dateLabel(calendar, time)} (${unit || "time"} ${formatNumber(time)})`;
}

/** Name of the time column of a table, and a cell in it. */
export const timeHeading = (unit: string, calendar: Calendar | null): string => (calendar ? "Date" : unit ? `Time (${unit})` : "Time");
export const timeCell = (time: number | undefined, calendar: Calendar | null): string =>
  calendar && time !== undefined ? dateLabel(calendar, time) : formatNumber(time);

/** A moment inside a sentence: "5 Mar 2020", or "12.5 day". Midnight goes without saying. */
export const timeText = (time: number, unit: string, calendar: Calendar | null): string =>
  calendar ? dateLabel(calendar, time).replace(/, 00:00$/, "") : `${formatNumber(time)} ${unit}`.trim();
