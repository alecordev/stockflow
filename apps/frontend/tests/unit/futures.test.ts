import { describe, expect, it } from "vitest";
import type { DiscoverResult, DiscoveryBox, ForecastResult, Score, Tipping } from "@/lib/api";
import { comparable, sharedCalendar } from "@/lib/compare";
import { calendarFrom } from "@/lib/dates";
import { defaultCutoffs, readDataTimes } from "@/lib/definition";
import { boxQuality, boxSentence, limitText, mainParameters, noBoxReason, outcomeText, rangeBars } from "@/lib/discovery";
import { bandCalibre, biasText, binomialAtMost, forecastVerdict, skillText } from "@/lib/forecast";
import { bestAlong, drawnOptions, switchText, worthRows } from "@/lib/information";
import type { Scenario } from "@/lib/definition";
import { readIntent } from "@/lib/run-settings";
import { buildDiscovery, buildForecast, buildInformation, defaultRow } from "@/lib/specs";
import { balancesAt, cycleAt, segmentsOf, settled } from "@/lib/tipping";

const labels = (id: string) => ({ label: id.toUpperCase(), unit: id === "delay" ? "day" : "" });

describe("a forecast in words", () => {
  const score = (change: Partial<Score> = {}): Score => ({
    points: 20, rmse: 1, mae: 1, bias: 0, crps: 1, coverage_50: 0.5, coverage_90: 0.9, naive_rmse: 2, skill: 0.5, ...change,
  });
  const verdict = (scores: Score[], converged = true) => {
    const checks = [{ from: 1, to: 2, converged, parameters: {}, forecasts: [] }] as ForecastResult["checks"];
    return forecastVerdict({ checks, scores: scores.map((item, index) => ({ variable: `v${index}`, data: "d", score: item })) }, (id) => id);
  };

  it("computes binomial chances", () => {
    // Two coins: at most one head has the chance 3/4. Ten tries at 0.9: 1 - 0.9^10.
    expect(binomialAtMost(1, 2, 0.5)).toBeCloseTo(0.75, 12);
    expect(binomialAtMost(9, 10, 0.9)).toBeCloseTo(1 - 0.9 ** 10, 12);
    expect(binomialAtMost(10, 10, 0.9)).toBeCloseTo(1, 12);
  });

  it("compares with assuming no change", () => {
    expect(skillText(0.31)).toBe("31% better than assuming no change");
    expect(skillText(-0.4)).toBe("40% worse than assuming no change");
    expect(skillText(-1.5)).toBe("Errors 2.5 times as large as when assuming no change");
    expect(skillText(0.001)).toBe("As good as assuming no change");
    expect(skillText(null)).toMatch(/did not change/);
    expect(biasText(-2, "kg")).toBe("2 kg too low on average");
  });

  it("calls bands wrong only when chance does not explain it", () => {
    expect(bandCalibre({ points: 4, coverage_50: 0.25, coverage_90: 0.75 })).toBe("fits");
    expect(bandCalibre({ points: 40, coverage_50: 0.25, coverage_90: 0.6 })).toBe("narrow");
    expect(bandCalibre({ points: 40, coverage_50: 0.95, coverage_90: 1 })).toBe("wide");
  });

  it("gives no verdict on few points or an unsettled calibration", () => {
    expect(verdict([score({ points: 4, skill: 0.9 })])).toMatchObject({ tone: "info", title: "Too few points for a verdict" });
    expect(verdict([score()], false).tone).toBe("warn");
    expect(verdict([]).title).toMatch(/Nothing to compare/);
  });

  it("judges when there is enough", () => {
    expect(verdict([score()]).tone).toBe("good");
    expect(verdict([score({ skill: -0.2 })]).tone).toBe("bad");
    expect(verdict([score(), score({ skill: 0 })])).toMatchObject({ tone: "warn", text: "It is no better than assuming no change for v1." });
    expect(verdict([score({ coverage_90: 0.5, coverage_50: 0.2 })]).text).toMatch(/too narrow for v0/);
  });
});

describe("conditions as sentences", () => {
  const box: DiscoveryBox = {
    limits: { delay: { min: 6, max: null, p_value: 0.2 }, demand: { min: 120, max: null, p_value: 0.001 } },
    coverage: 0.8, density: 0.9, mass: 0.2, runs: 9,
  };
  const result = {
    of_interest: 2,
    importance: { demand: 0.7, delay: 0.2, price: 0.1 },
    samples: { parameters: { price: [1, 3, 2, 2], demand: [100, 200, 150, 100], delay: [0, 10, 5, 5] }, outcome: [1, 2, 3, 4], of_interest: [true, true, false, false] },
  };
  it("name limits, surest first, with units", () => {
    expect(boxSentence(box, labels)).toBe("DEMAND above 120 and DELAY above 6 day");
    expect(limitText({ min: 1, max: 2 })).toBe("between 1 and 2");
    expect(outcomeText({ label: "Prey", reduce: "min", min: null, max: 5 })).toBe("lowest value of Prey below 5");
    expect(boxSentence({ ...box, limits: {} }, labels)).toBe("Under any conditions");
  });
  it("explain coverage and density against all runs", () => {
    const quality = boxQuality(box, result);
    expect(quality.coverage).toBe("These conditions hold in 80% of the 2 runs with the outcome.");
    expect(quality.density).toBe("Where they hold, the outcome follows in 90% of the 9 runs, against 50% of all runs.");
  });
  it("show the limited part of each range", () => {
    const bars = rangeBars(result, box, labels);
    expect(bars.map((bar) => bar.id)).toEqual(["demand", "delay", "price"]);
    expect(bars[0]!.part).toEqual({ from: 20, to: 100 });
    expect(bars[1]).toMatchObject({ part: { from: 60, to: 100 }, doubtful: true });
    expect(bars[2]).toMatchObject({ part: null, text: "any value" });
    expect(mainParameters(result, undefined)).toEqual(["demand", "delay"]);
  });
  it("say why there is no box", () => {
    const none = (of_interest: number) => noBoxReason({ ...result, boxes: [], of_interest } as unknown as DiscoverResult)?.title;
    expect([none(0), none(2), none(4)]).toEqual(["The outcome never happened", "No simple conditions explain the outcome", "The outcome always happened"]);
    expect(noBoxReason({ ...result, boxes: [box] })).toBeNull();
  });
});

describe("the value of information", () => {
  // Option b = x crosses option a = 3 at x = 3.
  const curve = { x: [0, 2, 4, 6], options: { a: [3, 3, 3, 3], b: [0, 2, 4, 6] } };
  it("finds where the best option changes", () => {
    const stretches = bestAlong(curve, "maximize");
    expect(stretches).toEqual([{ from: 0, to: 3, option: "a" }, { from: 3, to: 6, option: "b" }]);
    expect(bestAlong(curve, "minimize").map((item) => item.option)).toEqual(["b", "a"]);
    expect(switchText(stretches, (name) => name.toUpperCase(), "kg")).toBe("A is best below 3 kg, B above it.");
    expect(switchText(stretches.slice(0, 1), String, "")).toMatch(/would not change the choice/);
    const three = [...stretches, { from: 6, to: 9, option: "a" }];
    expect(switchText(three, String, "")).toBe("a is best below 3, b from 3 to 6, and a above 6.");
  });
  it("draws at most eight options, the best ones, each in its colour", () => {
    const options = Array.from({ length: 10 }, (_, index) => ({ name: `o${index}`, title: "", mean: index, p05: 0, p95: 0, best_share: 0 }));
    const objective = { variable: "", label: "", unit: "", goal: "maximize" as const, reduce: "mean" };
    const drawn = drawnOptions({ options, objective });
    expect(drawn.map((option) => option.name)).toEqual(["o2", "o3", "o4", "o5", "o6", "o7", "o8", "o9"]);
    expect(drawn.map((option) => option.slot)).toEqual([0, 1, 2, 3, 4, 5, 6, 7]);
    expect(drawnOptions({ options, objective: { ...objective, goal: "minimize" } })[0]!.name).toBe("o0");
  });
  it("ranks constants and marks those that may be worth nothing", () => {
    const { rows, scale } = worthRows({ a: { value: 1, low: 0, high: 2, share: 0.1 }, b: { value: 5, low: 4, high: 6, share: 0.5 } });
    expect(rows.map((row) => [row.id, row.worthless])).toEqual([["b", false], ["a", true]]);
    expect(scale).toBe(6);
    expect(worthRows({}).scale).toBe(1);
  });
});

describe("a bifurcation diagram", () => {
  // A fold: x = 1 + r and x = 1 - r with r = sqrt(1 - p), walked along the curve.
  const parameter = [0, 0.75, 1, 0.75, 0];
  const branches: Tipping["branches"] = [{ parameter, values: { x: [2, 1.5, 1, 0.5, 0] }, stability: ["stable", "stable", "stable", "unstable", "unstable"] }];
  it("cuts a branch where its stability changes, without a gap", () => {
    expect(segmentsOf(branches[0]!, "x")).toEqual([
      { line: "solid", points: [[0, 2], [0.75, 1.5], [1, 1], [0.75, 0.5]] },
      { line: "dashed", points: [[0.75, 0.5], [0, 0]] },
    ]);
    expect(segmentsOf(branches[0]!, "y")).toEqual([]);
  });
  it("does not make a line of its own out of the tipping point", () => {
    const fold = { ...branches[0]!, stability: ["stable", "stable", "neutral", "unstable", "unstable"] as const };
    expect(segmentsOf({ ...fold, stability: [...fold.stability] }, "x")).toEqual(segmentsOf(branches[0]!, "x"));
    expect(settled(["stable", "neutral", "neutral"])).toEqual(["stable", "neutral", "neutral"]);
  });
  it("finds every state of balance at one value", () => {
    expect(balancesAt({ branches }, "x", 0.375)).toEqual([{ value: 1.75, stability: "stable" }, { value: 0.25, stability: "unstable" }]);
    expect(balancesAt({ branches }, "x", 0.75).map((item) => item.value)).toEqual([1.5, 0.5]);
    expect(balancesAt({ branches }, "x", 2)).toEqual([]);
  });
  it("reads the range of an oscillation in any order", () => {
    const cycles = { parameter: [4, 0], low: { x: [-2, 0] }, high: { x: [2, 0] } };
    expect(cycleAt(cycles, "x", 2)).toEqual({ low: -1, high: 1 });
    expect(cycleAt(cycles, "x", 4)).toEqual({ low: -2, high: 2 });
    expect(cycleAt(cycles, "x", -1)).toBeNull();
    expect(cycleAt(null, "x", 1)).toBeNull();
  });
});

describe("definitions made in the forms", () => {
  const time = { start: 0, stop: 10 };
  const constant = { id: "rate", label: "Rate", value: 1, unit: "", doc: "", min: 0, max: 2, step: 0.1 };
  const row = defaultRow(constant);
  it("checks the cutoffs of a forecast", () => {
    expect(buildForecast({ calibration: "c", cutoffs: [6, undefined, 3], horizon: undefined, time }).spec).toEqual({ calibration: "c", cutoffs: [3, 6] });
    expect(buildForecast({ calibration: "c", cutoffs: [10], horizon: undefined, time }).problem).toMatch(/not between/);
    expect(buildForecast({ calibration: "c", cutoffs: [], horizon: undefined, time }).problem).toMatch(/at least one/);
    expect(buildForecast({ calibration: "c", cutoffs: [3, 3], horizon: undefined, time }).problem).toMatch(/only once/);
    expect(buildForecast({ calibration: "", cutoffs: [3], horizon: undefined, time }).problem).toMatch(/calibration/);
  });
  it("needs an outcome with a limit", () => {
    const outcome = { variable: "x", reduce: "min" as const, min: undefined, max: 5 };
    expect(buildDiscovery({ outcome, rows: [row], runs: 100, seed: 1 }).spec).toEqual({
      outcome: { variable: "x", reduce: "min", max: 5 }, parameters: { rate: { distribution: "uniform", min: 0, max: 2 } }, runs: 100, seed: 1,
    });
    expect(buildDiscovery({ outcome: { ...outcome, max: undefined }, rows: [row], runs: 100, seed: 1 }).problem).toMatch(/above or below/);
    expect(buildDiscovery({ outcome, rows: [row], runs: 10, seed: 1 }).problem).toMatch(/50/);
  });
  it("refuses an unknown that an option sets itself", () => {
    const objective = { variable: "x", goal: "maximize" as const, reduce: "mean" as const };
    const scenarios: Scenario[] = [{ name: "base", title: "Base", overrides: {} }, { name: "fast", title: "Fast", overrides: { rate: 2 } }];
    const input = { options: ["base", "fast"], objective, rows: [row], runs: 200, seed: undefined, scenarios };
    expect(buildInformation(input).problem).toMatch(/Fast sets rate itself/);
    expect(buildInformation({ ...input, options: ["base"] }).problem).toMatch(/two scenarios/);
    expect(buildInformation({ ...input, rows: [{ ...row, constant: "other" }] }).spec).toMatchObject({ options: ["base", "fast"], runs: 200 });
  });
  it("suggests cutoffs that leave measurements to predict, also for dates", () => {
    const definition = { time: { start: 0, stop: 30, unit: "day", origin: "2020-03-01" }, data: { a: { times: ["2020-03-02", "2020-03-04", "2020-03-06", "2020-03-08"], values: [1, 2, 3, 4] } } };
    expect(readDataTimes(definition, "a")).toEqual([1, 3, 5, 7]);
    expect(defaultCutoffs(definition, ["a"])).toEqual([3, 5]);
    expect(defaultCutoffs({ time: { start: 0, stop: 30 } }, [])).toEqual([15]);
  });
  it("opens the run settings from a link", () => {
    expect(readIntent("calibrate", "a,b")).toEqual({ kind: "calibrate", measured: ["a", "b"] });
    expect(readIntent("forecast", undefined)).toEqual({ kind: "forecast" });
    expect(readIntent("anything", "a")).toBeNull();
  });
});

describe("comparing runs with dates", () => {
  const run = (origin: string | null, stop = 10) => ({ times: [0, stop], calendar: calendarFrom({ origin, unit: "day", step: 1 }) });
  it("shows dates only when equal numbers are equal dates", () => {
    expect(sharedCalendar([run("2020-01-01"), run("2020-01-01", 20)])).toMatchObject({ differ: false });
    expect(sharedCalendar([run("2020-01-01"), run("2020-01-01", 20)]).calendar).not.toBeNull();
    expect(sharedCalendar([run("2020-01-01"), run("2020-02-01")])).toEqual({ calendar: null, differ: true });
    expect(sharedCalendar([run("2020-01-01"), run(null)])).toEqual({ calendar: null, differ: true });
    expect(sharedCalendar([run(null), run(null)])).toEqual({ calendar: null, differ: false });
  });
  it("leaves out runs without curves", () => {
    for (const kind of ["forecast", "discover", "information"] as const) expect(comparable({ kind, status: "succeeded" })).toBe(false);
  });
});
