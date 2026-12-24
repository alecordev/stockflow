"use client";

import { createContext, useContext, useMemo } from "react";
import type { ResultBase } from "@/lib/api";
import { calendarOf, type Calendar } from "@/lib/dates";

/**
 * The calendar of the time axes below. A context, because every chart, table and control of a
 * result needs the same one; without it, times are shown as numbers.
 */
const CalendarContext = createContext<Calendar | null>(null);

export const useCalendar = (): Calendar | null => useContext(CalendarContext);

export function CalendarProvider({ calendar, children }: { calendar: Calendar | null; children: React.ReactNode }) {
  return <CalendarContext value={calendar}>{children}</CalendarContext>;
}

/** Dates for everything inside, when the result has them. */
export function ResultCalendar({ time, children }: { time: ResultBase["time"]; children: React.ReactNode }) {
  const calendar = useMemo(() => calendarOf(time), [time]);
  return <CalendarProvider calendar={calendar}>{children}</CalendarProvider>;
}
