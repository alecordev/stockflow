import { describe, expect, it } from "vitest";
import { defaultRange, niceCeil, readConstants, readScenarios, readTime } from "@/lib/definition";
import { findIssueLine, locateIssue } from "@/lib/issues";
import { buildOptimization, buildSensitivity, defaultRow } from "@/lib/specs";
import { histogram } from "@/lib/stats";

describe("reading a definition", () => {
  it("reads both forms of constants and every element of arrays", () => {
    const constants = readConstants({
      dimensions: { region: ["north", "south"], age: ["young", "old"] },
      constants: {
        birth_rate: 0.3,
        predation: { value: 0.035, unit: "1/season", range: [0, 0.05, 0.001] },
        growth: { dims: ["region"], value: { north: 0.02 } },
        share: { dims: ["region", "age"], value: [[1, 2], [3, 4]] },
        same: { dims: ["region"], value: 7 },
      },
    });
    expect(constants.map((item) => item.id)).toEqual([
      "birth_rate",
      "predation",
      "growth[north]",
      "share[north,young]",
      "share[north,old]",
      "share[south,young]",
      "share[south,old]",
      "same[north]",
      "same[south]",
    ]);
    expect(constants[0]).toMatchObject({ label: "birth rate", value: 0.3, min: 0, max: 1 });
    expect(constants[1]).toMatchObject({ min: 0, max: 0.05, step: 0.001, unit: "1/season" });
    expect(constants[5]).toMatchObject({ label: "share [south,young]", value: 3 });
  });

  it("always offers the base scenario", () => {
    expect(readScenarios({}).map((item) => item.name)).toEqual(["base"]);
    expect(readScenarios({ scenarios: { fast: { set: { k: 2 } } } })[1]).toEqual({
      name: "fast",
      title: "fast",
      overrides: { k: 2 },
    });
  });

  it("survives a document without the expected sections", () => {
    expect(readTime({ time: 3 })).toMatchObject({ start: 0, stop: 100, method: "euler" });
    expect(readConstants({ constants: null })).toEqual([]);
  });

  it("derives slider ranges", () => {
    expect(defaultRange(0)).toEqual([0, 1, 0.01]);
    expect(defaultRange(-3)).toEqual([-10, 0, 0.1]);
    expect(niceCeil(0.07)).toBe(0.1);
  });
});

describe("findIssueLine", () => {
  const yaml = "name: x\nstocks:\n  births: {initial: 1}\nflows:\n  births: a * b\ncharts:\n  - {title: A, y: [births]}\n";

  it("finds a key inside its own section", () => {
    expect(findIssueLine(yaml, "yaml", "flows.births")).toBe(5);
    expect(findIssueLine(yaml, "yaml", "stocks.births.initial")).toBe(3);
  });

  it("falls back to the closest parent and gives up on unknown sections", () => {
    expect(findIssueLine(yaml, "yaml", "flows.deaths")).toBe(4);
    expect(findIssueLine(yaml, "yaml", "lookups.table")).toBeNull();
    expect(findIssueLine(yaml, "yaml", "")).toBeNull();
  });

  it("uses the line that a syntax error mentions", () => {
    expect(locateIssue(yaml, "yaml", { path: "", message: "cannot read YAML: line 4, column 2" })).toBe(4);
    expect(locateIssue(yaml, "yaml", { path: "", message: "no stocks" })).toBeNull();
  });

  it("reads TOML tables and JSON keys", () => {
    const toml = 'name = "x"\n[flows]\nbirths = "a"\n[flows.deaths]\nequation = "b"\n';
    expect(findIssueLine(toml, "toml", "flows.births")).toBe(3);
    expect(findIssueLine(toml, "toml", "flows.deaths")).toBe(4);
    expect(findIssueLine('{\n  "flows": {\n    "births": "a"\n  }\n}', "json", "flows.births")).toBe(3);
  });
});

describe("run definitions made in the form", () => {
  const [constant] = readConstants({ constants: { rate: { value: 0.5, range: [0, 1, 0.1] } } });

  it("builds a sensitivity spec or says what is missing", () => {
    const input = { rows: [defaultRow(constant!)], outputs: ["x"], method: "monte_carlo", runs: 100, sampling: "random", seed: undefined } as const;
    expect(buildSensitivity(input).spec).toEqual({
      runs: 100,
      sampling: "random",
      parameters: { rate: { distribution: "uniform", min: 0, max: 1 } },
      outputs: ["x"],
    });
    expect(buildSensitivity({ ...input, method: "sobol" }).spec).toMatchObject({ method: "sobol", runs: 100 });
    expect(buildSensitivity({ ...input, outputs: [] }).problem).toMatch(/observe/);
    const wrong = { ...defaultRow(constant!, "triangular"), values: { min: 0, mode: 5, max: 1 } };
    expect(buildSensitivity({ ...input, rows: [wrong] }).problem).toMatch(/mode/);
  });

  it("sends either a measure or a data series", () => {
    const input = {
      goal: "maximize", variable: "x", reduce: "mean", data: "seen",
      rows: [{ constant: "rate", min: 0, max: 1 }], maxEvaluations: 50,
    } as const;
    expect(buildOptimization(input).spec).toEqual({
      goal: "maximize", variable: "x", reduce: "mean", parameters: { rate: [0, 1] }, max_evaluations: 50,
    });
    expect(buildOptimization({ ...input, goal: "fit" }).spec).toMatchObject({ goal: "fit", data: "seen" });
    expect(buildOptimization({ ...input, rows: [{ constant: "rate", min: 1, max: 1 }] }).problem).toMatch(/below/);
  });
});

describe("histogram", () => {
  it("counts every value once, including the maximum", () => {
    const bins = histogram([0, 1, 2, 3, 4, 5, 6, 7, 8, 10], 5);
    expect(bins.map((bin) => bin.count)).toEqual([2, 2, 2, 2, 2]);
    expect(bins.at(-1)).toMatchObject({ to: 10 });
  });

  it("handles identical and missing values", () => {
    expect(histogram([3, 3, Number.NaN])).toEqual([{ from: 3, to: 3, count: 2 }]);
    expect(histogram([])).toEqual([]);
  });
});
