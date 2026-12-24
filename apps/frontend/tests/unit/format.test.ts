import { describe, expect, it } from "vitest";
import { formatCompact, formatChange, formatDuration, formatNumber, formatPercent, formatRelativeTime, plural } from "@/lib/format";

describe("formatNumber", () => {
  it.each([
    [0, "0"],
    [1234.567, "1,235"],
    [12.3456, "12.35"],
    [0.035, "0.035"],
    [0.00123456, "0.001235"],
    [0.69314, "0.6931"],
    [-2.5, "\u22122.5"],
    [1.5e-7, "1.5e\u22127"],
    [2e18, "2e18"],
    [null, "–"],
    [Number.NaN, "–"],
  ])("formats %s as %s", (value, expected) => {
    expect(formatNumber(value)).toBe(expected);
  });

  it("honours the number of significant digits", () => {
    expect(formatNumber(-0.4812, 2)).toBe("\u22120.48");
  });
});

describe("formatCompact", () => {
  it.each([
    [950, "950"],
    [9999, "9,999"],
    [12_900, "12.9K"],
    [999_990, "1M"],
    [4_200_000, "4.2M"],
    [-3.1e9, "\u22123.1B"],
    [100_000, "100K"],
  ])("formats %s as %s", (value, expected) => {
    expect(formatCompact(value)).toBe(expected);
  });
});

describe("durations, shares and dates", () => {
  it("scales durations", () => {
    expect(formatDuration(42)).toBe("42 ms");
    expect(formatDuration(3400)).toBe("3.4 s");
    expect(formatDuration(125_000)).toBe("2 min 5 s");
    expect(formatDuration(null)).toBe("–");
  });

  it("clamps percentages", () => {
    expect(formatPercent(0.426)).toBe("43%");
    expect(formatPercent(1.2)).toBe("100%");
  });

  it("writes changes with their sign, also beyond 100%", () => {
    expect([-0.5, 2, -1.2, 0, -0.001].map(formatChange)).toEqual(["−50%", "+200%", "−120%", "0%", "0%"]);
  });

  it("describes how long ago something happened", () => {
    const now = Date.parse("2026-01-10T12:00:00Z");
    expect(formatRelativeTime("2026-01-10T11:59:50Z", now)).toBe("just now");
    expect(formatRelativeTime("2026-01-10T11:30:00Z", now)).toBe("30 min ago");
    expect(formatRelativeTime("2026-01-09T12:00:00Z", now)).toBe("yesterday");
    expect(formatRelativeTime("nonsense", now)).toBe("");
  });

  it("chooses singular and plural", () => {
    expect(plural(1, "run")).toBe("1 run");
    expect(plural(2, "auxiliary", "auxiliaries")).toBe("2 auxiliaries");
  });
});
