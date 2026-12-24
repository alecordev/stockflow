import { describe, expect, it } from "vitest";
import { calendarFrom, calendarOf, calendarUnit, dateLabel, dateTicks, formatDate, parseDate, timeCell, timeHeading, timeText, timeTitle } from "@/lib/dates";

const stamp = (text: string) => parseDate(text)!;
const labels = (from: string, to: string, step = 1) => {
  const calendar = calendarFrom({ origin: from, unit: "day", step })!;
  return dateTicks(calendar, 0, calendar.timeAt(stamp(to))).map((tick) => tick.label);
};

describe("reading and writing dates", () => {
  it("reads ISO dates only, and only those that exist", () => {
    expect(parseDate("1970-01-02")).toBe(86_400_000);
    expect(parseDate("1970-01-01T06:30")).toBe(6.5 * 3_600_000);
    expect(parseDate("0050-01-01")).toBeLessThan(stamp("1000-01-01"));
    for (const wrong of ["2021-02-29", "2020-13-01", "3/4/2020", "2020", "2020-01-01T25:00"]) expect(parseDate(wrong)).toBeNull();
  });

  it("writes them without a doubt about day and month", () => {
    expect(formatDate(stamp("2020-03-05"))).toBe("5 Mar 2020");
    expect(formatDate(stamp("2020-03-05T06:05"), true)).toBe("5 Mar 2020, 06:05");
  });

  it("knows the units of the calendar as the engine does", () => {
    expect(["days", "Week", "yr", "min", "month"].map(calendarUnit)).toEqual(["day", "week", "year", "minute", "month"]);
    expect(calendarUnit("season")).toBeNull();
    expect(calendarUnit("")).toBeNull();
  });
});

describe("the calendar of a model", () => {
  it("counts days and weeks with a fixed length", () => {
    const calendar = calendarFrom({ origin: "2020-02-28", unit: "day", step: 1 })!;
    expect(dateLabel(calendar, 2)).toBe("1 Mar 2020");
    expect(calendar.timeAt(stamp("2020-03-01"))).toBe(2);
    expect(dateLabel(calendarFrom({ origin: "2020-01-01", unit: "weeks", step: 1 })!, 1.5)).toBe("11 Jan 2020");
  });

  it("follows months and years, whatever their length", () => {
    const months = calendarFrom({ origin: "2020-01-31", unit: "month", step: 1 })!;
    // The last day of a shorter month, and half-way through March: 31 March + 15 of 30 days.
    expect(dateLabel(months, 1)).toBe("29 Feb 2020");
    expect(months.stampAt(2.5)).toBe((stamp("2020-03-31") + stamp("2020-04-30")) / 2);
    expect(months.timeAt(months.stampAt(-3.25))).toBeCloseTo(-3.25, 9);
    const years = calendarFrom({ origin: "1990-01-01", unit: "year", step: 1 })!;
    expect(dateLabel(years, 10)).toBe("1 Jan 2000");
    expect(years.timeAt(stamp("1995-07-01"))).toBeCloseTo(5.5, 9);
  });

  it("does not exist without an origin or a unit of the calendar", () => {
    expect(calendarFrom({ origin: null, unit: "day", step: 1 })).toBeNull();
    expect(calendarFrom({ origin: "2020-01-01", unit: "season", step: 1 })).toBeNull();
    expect(calendarFrom({ origin: "soon", unit: "day", step: 1 })).toBeNull();
  });

  it("adds the time of day when points are less than a day apart", () => {
    expect(dateLabel(calendarFrom({ origin: "2020-01-01", unit: "day", step: 0.25 })!, 1.25)).toBe("2 Jan 2020, 06:00");
    expect(dateLabel(calendarFrom({ origin: "2020-01-01", unit: "hour", step: 1 })!, 30)).toBe("2 Jan 2020, 06:00");
    expect(calendarFrom({ origin: "2020-01-01", unit: "month", step: 1 })!.fine).toBe(false);
  });
});

describe("the calendar of a result", () => {
  const calendar = calendarOf({ values: [0, 1, 3], dates: ["2020-01-01", "2020-02-01", "2020-04-01"] })!;
  it("lies between the given dates in proportion", () => {
    expect(calendar.stampAt(0.5)).toBe((stamp("2020-01-01") + stamp("2020-02-01")) / 2);
    expect(calendar.stampAt(2)).toBe((stamp("2020-02-01") + stamp("2020-04-01")) / 2);
    expect(dateLabel(calendar, 3)).toBe("1 Apr 2020");
    expect(calendar.timeAt(stamp("2020-02-01"))).toBe(1);
  });
  it("goes on at the same pace beyond the ends", () => {
    expect(calendar.stampAt(-1)).toBe(2 * stamp("2020-01-01") - stamp("2020-02-01"));
  });
  it("is absent without dates", () => {
    expect(calendarOf({ values: [0, 1], dates: null })).toBeNull();
    expect(calendarOf({ values: [], dates: [] })).toBeNull();
    expect(calendarOf({ values: [0, 1], dates: ["2020-01-01"] })).toBeNull();
    expect(calendarOf({ values: [0, 1] })).toBeNull();
  });
  it("works with a single point", () => {
    expect(dateLabel(calendarOf({ values: [5], dates: ["2020-01-01"] })!, 5)).toBe("1 Jan 2020");
  });
});

describe("ticks of a time axis", () => {
  it("stand at round moments and name the year once", () => {
    expect(labels("2020-10-15", "2021-03-10")).toEqual(["Nov 2020", "Dec", "Jan 2021", "Feb", "Mar"]);
    expect(labels("1990-06-01", "2030-01-01")).toEqual(["2000", "2010", "2020", "2030"]);
    expect(labels("2020-03-01", "2020-03-06")).toEqual(["1 Mar 2020", "2 Mar", "3 Mar", "4 Mar", "5 Mar", "6 Mar"]);
    // Mondays
    expect(labels("2020-03-01", "2020-04-01")).toEqual(["2 Mar 2020", "9 Mar", "16 Mar", "23 Mar", "30 Mar"]);
    expect(labels("2020-03-01", "2020-03-02", 0.1)).toEqual(["1 Mar, 00:00", "06:00", "12:00", "18:00", "2 Mar, 00:00"]);
  });
  it("carry the model time that they mark", () => {
    const calendar = calendarFrom({ origin: "2020-03-01", unit: "day", step: 1 })!;
    expect(dateTicks(calendar, 0, 120).map((tick) => tick.time)).toEqual([0, 31, 61, 92]);
  });
  it("never leave an axis bare", () => {
    const calendar = calendarFrom({ origin: "2020-03-01", unit: "day", step: 1 })!;
    expect(dateTicks(calendar, 4, 4)).toEqual([{ time: 4, label: "5 Mar 2020" }]);
    for (let span = 0.01; span < 200_000; span *= 1.7) {
      const count = dateTicks(calendar, 3.3, 3.3 + span).length;
      expect(count, `span ${span}`).toBeGreaterThanOrEqual(1);
      expect(count, `span ${span}`).toBeLessThanOrEqual(8);
    }
  });
});

describe("times in words", () => {
  const calendar = calendarFrom({ origin: "2020-03-01", unit: "day", step: 1 })!;
  it("show the date and the number behind it, or the number alone", () => {
    expect(timeTitle(12, "day", calendar)).toBe("13 Mar 2020 (day 12)");
    expect(timeTitle(12, "day", null)).toBe("12 day");
    expect([timeHeading("day", calendar), timeHeading("day", null), timeHeading("", null)]).toEqual(["Date", "Time (day)", "Time"]);
    const fine = calendarFrom({ origin: "2020-03-01", unit: "day", step: 0.5 })!;
    expect([1, 1.5].map((time) => timeText(time, "day", fine))).toEqual(["2 Mar 2020", "2 Mar 2020, 12:00"]);
    expect(timeText(1.5, "day", null)).toBe("1.5 day");
    expect([timeCell(1, calendar), timeCell(1, null)]).toEqual(["2 Mar 2020", "1"]);
  });
});
