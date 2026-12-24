import { describe, expect, it } from "vitest";
import type { Dataset, Loops, PolicyResult, SimulateResult } from "@/lib/api";
import { finalRows, pickDataset, readComparison, sharedVariables, writeComparison, type Compared } from "@/lib/compare";
import { readTests } from "@/lib/definition";
import { diagramNodes, dominancePhases, dominantAt, planLoops } from "@/lib/dominance";
import { createLabelLookup } from "@/lib/names";
import { heightOf, objectiveName, objectiveRanges } from "@/lib/policy";
import { comparable, comparedNames } from "@/lib/compare";
import { buildCalibration, buildPolicy, type ParameterRow } from "@/lib/specs";

const loop = (id: string, scores: number[], polarity: "R" | "B" = "R") => ({
  id,
  nodes: [id],
  polarity,
  scores,
  share: scores.reduce((sum, value) => sum + Math.abs(value), 0) / scores.length,
});

describe("loop dominance", () => {
  const loops: Loops = {
    time: { unit: "day", values: [0, 1, 2] },
    loops: [loop("weak", [0.1, 0.1, 0.1]), loop("late", [0.2, 0.2, 0.9]), loop("early", [-0.7, -0.7, 0], "B")],
    complete: true,
  };

  it("names and orders loops by strength and finds the dominant one", () => {
    const { shown, others } = planLoops(loops);
    expect(shown.map(({ id, name, slot }) => [id, name, slot])).toEqual([["early", "B1", 0], ["late", "R1", 1], ["weak", "R2", 2]]);
    expect(others).toBeNull();
    expect(dominantAt(shown, 0)?.id).toBe("early");
    expect(dominancePhases(shown, loops.time.values)).toMatchObject([
      { from: 0, to: 2, loop: { id: "early" } },
      { from: 2, to: 2, loop: { id: "late" } },
    ]);
  });

  it("adds up the ninth and later loops by sign", () => {
    const many = Array.from({ length: 10 }, (_, index) => loop(`l${index}`, [1 - index / 100, 0, 0]));
    many.push(loop("minus", [-0.01, 0, 0], "B"));
    const { shown, others } = planLoops({ ...loops, loops: many });
    expect(shown).toHaveLength(8);
    expect(others!.positive[0]).toBeCloseTo(0.92 + 0.91);
    expect(others!.negative[0]).toBeCloseTo(-0.01);
  });

  it("joins array elements into the nodes of the diagram", () => {
    expect(diagramNodes(["pop[north]", "pop[south]", "births[south]"])).toEqual(["pop", "births"]);
  });
});

describe("comparing runs", () => {
  const dataset = (name: string, series: Dataset["series"]): Dataset => ({ name, title: name, parameters: {}, series, summary: {} });
  const run = (slot: number, series: Dataset["series"], unit = "kg"): Compared => ({
    runId: `r${slot}`,
    name: `r${slot}`,
    slot,
    timeUnit: "day",
    calendar: null,
    times: [0, 1],
    dataset: dataset("base", series),
    labels: createLabelLookup([{ id: "b", label: "B", unit, kind: "stock", doc: "" }]),
  });

  it("finds shared variables and reports different units", () => {
    const runs = [run(0, { a: [1, 2], b: [1, 2] }), run(1, { b: [1, 2], a: [0, 0], c: [1, 1] }, "t")];
    expect(sharedVariables(runs)).toEqual({ shared: ["a"], conflicting: ["b"] });
  });

  it("measures final differences from the first run", () => {
    const [row] = finalRows([run(0, { a: [1, -4] }), run(1, { a: [1, -5] }), run(2, { a: [1, null] })], ["a"]);
    expect(row).toEqual({ id: "a", finals: [-4, -5, null], changes: [0, -1, null], shares: [0, -0.25, null] });
    expect(finalRows([run(0, { a: [0] }), run(1, { a: [3] })], ["a"])[0]!.shares).toEqual([null, null]);
  });

  it("keeps the choice in the address", () => {
    const text = "runs=a,b:custom&vars=pop[north,young];prey";
    const chosen = readComparison(new URLSearchParams(text));
    expect(chosen).toEqual({ runs: [{ id: "a" }, { id: "b", dataset: "custom" }], variables: ["pop[north,young]", "prey"] });
    expect(readComparison(new URLSearchParams(writeComparison(chosen)))).toEqual(chosen);
    expect(readComparison(new URLSearchParams("runs=a,b,c,d,e")).runs).toHaveLength(4);
    expect(readComparison(new URLSearchParams("runs=a,a,b:x,b")).runs).toHaveLength(3);
  });

  it("prefers the dataset that was asked for", () => {
    const result = { datasets: [dataset("base", {}), dataset("custom", {})] } as unknown as SimulateResult;
    expect(pickDataset(result, "base")!.name).toBe("base");
    expect(pickDataset(result, undefined)!.name).toBe("custom");
  });
});

describe("policy results", () => {
  const objectives = [
    { label: "", variable: "cost", goal: "minimize", reduce: "mean" },
    { label: "Lives", variable: "lives", goal: "maximize", reduce: "final" },
  ] as const;

  it("puts better values higher on every axis", () => {
    const result = { objectives, front: [{ objectives: [1, 5] }, { objectives: [3, 9] }], baseline: [5, 1] } as unknown as PolicyResult;
    const ranges = objectiveRanges(result);
    expect(ranges).toEqual([{ min: 1, max: 5 }, { min: 1, max: 9 }]);
    expect(heightOf(1, ranges[0]!, "minimize")).toBe(1);
    expect(heightOf(9, ranges[1]!, "maximize")).toBe(1);
    expect(heightOf(2, { min: 2, max: 2 }, "maximize")).toBe(0.5);
    expect(objectives.map((item) => objectiveName(item, (id) => id))).toEqual(["cost, average", "Lives"]);
  });
});

describe("definitions of calibrations and policies", () => {
  const row: ParameterRow = { constant: "k", distribution: "uniform", values: { min: 0, max: 1 } };
  const calibration = { observations: [{ variable: "x", data: "d", error: "normal" as const }], rows: [row], samples: 4000, seed: 1 };
  const policy = {
    objectives: [{ variable: "x", goal: "maximize" as const, reduce: "mean" as const }],
    constraints: [],
    rows: [{ constant: "k", min: 0, max: 1 }],
    uncertain: [],
    measure: "worst" as const,
    futures: 50,
    population: 40,
    generations: 40,
  };

  it("builds a calibration or says what is missing", () => {
    expect(buildCalibration(calibration).spec).toEqual({
      observations: [{ variable: "x", data: "d", error: "normal" }],
      parameters: { k: { distribution: "uniform", min: 0, max: 1 } },
      samples: 4000,
      seed: 1,
    });
    expect(buildCalibration({ ...calibration, observations: [] }).problem).toContain("measurements");
    expect(buildCalibration({ ...calibration, samples: 10 }).problem).toContain("200");
    expect(buildCalibration({ ...calibration, rows: [] }).problem).toContain("estimate");
  });

  it("builds a policy search or says what is missing", () => {
    expect(buildPolicy(policy).spec).toEqual({
      objectives: [{ variable: "x", goal: "maximize", reduce: "mean" }],
      parameters: { k: [0, 1] },
      population: 40,
      generations: 40,
    });
    const uncertain = [{ ...row, constant: "u" }];
    expect(buildPolicy({ ...policy, uncertain }).spec).toMatchObject({ measure: "worst", futures: 50, uncertain: { u: { min: 0 } } });
    expect(buildPolicy({ ...policy, uncertain: [row] }).problem).toContain("both");
    expect(buildPolicy({ ...policy, constraints: [{ variable: "x", reduce: "min", min: undefined, max: undefined }] }).problem).toContain("lowest");
    expect(buildPolicy({ ...policy, population: 3 }).problem).toContain("8 to 400");
  });
});

describe("tests and data in a model", () => {
  it("reads both forms of tests and the measured points", () => {
    const definition = {
      tests: { short: "x > 0", long: { title: "Long", check: "y > 0", set: { k: 2 }, scenario: "fast" } },
    };
    expect(readTests(definition)).toEqual([
      { name: "short", title: "short", check: "x > 0", overrides: {}, scenario: null },
      { name: "long", title: "Long", check: "y > 0", overrides: { k: 2 }, scenario: "fast" },
    ]);
  });
});

describe("choice of runs to compare", () => {
  it("names the model only when there are several", () => {
    const run = (model: string, slot: number) => ({ model, slot, title: "Base" });
    expect(comparedNames([run("Hares", 0), run("Hares", 1)])).toEqual(["A: Base", "B: Base"]);
    expect(comparedNames([run("Hares", 0), run("Lynx", 2)])).toEqual(["A: Hares, Base", "C: Lynx, Base"]);
  });
  it("offers finished runs with curves", () => {
    expect(comparable({ kind: "policy", status: "succeeded" })).toBe(true);
    expect(comparable({ kind: "test", status: "succeeded" })).toBe(false);
    expect(comparable({ kind: "simulate", status: "failed" })).toBe(false);
  });
});
