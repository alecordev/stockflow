import { describe, expect, it } from "vitest";
import type { Dataset } from "@/lib/api";
import { createLabelLookup } from "@/lib/names";
import { groupByUnit, planPanels } from "@/lib/panels";

const dataset = (name: string, series: string[]): Dataset => ({
  name,
  title: name,
  parameters: {},
  series: Object.fromEntries(series.map((id) => [id, [1, 2]])),
  summary: {},
});
const names = ["pop[north]", "pop[south]", "total"];
const datasets = [dataset("base", names), dataset("fast", names)];
const labels = createLabelLookup([
  { id: "pop", label: "Population", unit: "person", kind: "stock", doc: "" },
  { id: "total", label: "Total", unit: "k", kind: "auxiliary", doc: "" },
]);
const spec = { id: "c1", title: "People", kind: "stacked", x: "time", y: ["pop"] } as const;

describe("planPanels", () => {
  it("draws one panel with a colour per element for one scenario", () => {
    const [panel, ...rest] = planPanels({ ...spec, y: ["pop"] }, datasets, new Set(["base"]), labels);
    expect(rest).toEqual([]);
    expect(panel).toMatchObject({ kind: "stacked", unit: "person", omitted: 0 });
    expect(panel!.series.map(({ key, slot }) => [key, slot])).toEqual([["pop[north]", 0], ["pop[south]", 1]]);
  });

  it("draws one panel per variable for several scenarios", () => {
    const panels = planPanels({ ...spec, y: ["pop"] }, datasets, new Set(["base", "fast"]), labels);
    expect(panels.map((panel) => panel.title)).toEqual(["Population [north]", "Population [south]"]);
    expect(panels[0]).toMatchObject({ kind: "line" });
  });

  it("turns values that never differ into reference lines", () => {
    const withLimit = (name: string, limit: number): Dataset => {
      const made = dataset(name, ["pop[north]"]);
      return { ...made, series: { ...made.series, "pop[south]": [limit, limit] } };
    };
    const plan = (other: number) =>
      planPanels({ ...spec, y: ["pop"] }, [withLimit("base", 5), withLimit("fast", other)], new Set(["base", "fast"]), labels);
    expect(plan(5)).toMatchObject([{ title: "People", references: [{ name: "Population [south]", value: 5 }] }]);
    expect(plan(6)).toHaveLength(2);
  });

  it("keeps a scenario's colour when others are hidden", () => {
    const phase = { ...spec, kind: "phase", x: "pop[north]", y: ["total"] } as const;
    const [panel] = planPanels({ ...phase, y: ["total"] }, datasets, new Set(["fast"]), labels);
    expect(panel!.series[0]).toMatchObject({ key: "fast", slot: 1, x: [1, 2] });
    expect(panel).toMatchObject({ xLabel: "Population [north] (person)", unit: "Total (k)" });
  });

  it("limits a panel to the palette and skips unknown variables", () => {
    const many = Array.from({ length: 11 }, (_, index) => `v[${index}]`);
    const [panel] = planPanels({ ...spec, y: ["v"] }, [dataset("base", many)], new Set(["base"]), labels);
    expect(panel!.series).toHaveLength(8);
    expect(panel!.omitted).toBe(3);
    expect(planPanels({ ...spec, y: ["nope"] }, datasets, new Set(["base"]), labels)).toEqual([]);
  });
});

describe("groupByUnit", () => {
  it("never mixes units", () => {
    expect(groupByUnit(["pop[north]", "total", "pop[south]"], labels)).toEqual([
      { unit: "person", names: ["pop[north]", "pop[south]"] },
      { unit: "k", names: ["total"] },
    ]);
  });
});
