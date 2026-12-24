import { describe, expect, it } from "vitest";
import { chooseDashboard, entryName, readDashboards, sameDashboard, titleDashboard, writeSavedDashboard } from "@/lib/game";
import { removeVariables, renameVariable } from "@/lib/model-edit";

const definition = {
  constants: { tax: 1 },
  stocks: { money: { initial: 1 }, people: { initial: 1 } },
  charts: [{ y: ["people"] }, { y: ["money"] }],
  dashboards: { overview: { title: "Overview", charts: ["0", "1", "upper.water"], numbers: ["money"], decisions: ["tax"], every: 2 }, short: {} },
};

describe("saved dashboards", () => {
  it("are read with ids of variables", () => {
    expect(readDashboards(definition)).toEqual([
      { name: "overview", title: "Overview", charts: ["0", "1", "upper_water"], numbers: ["money"], decisions: ["tax"], every: 2 },
      { name: "short", title: "short", charts: [], numbers: [], decisions: [], every: null },
    ]);
  });

  it("give way to the address, field by field", () => {
    const [saved] = readDashboards(definition);
    const fallback = () => ({ charts: ["x"], numbers: [], decisions: [] });
    expect(chooseDashboard({ numbers: ["people"] }, saved, fallback)).toEqual({ charts: saved!.charts, numbers: ["people"], decisions: ["tax"], every: 2 });
    expect(chooseDashboard({}, undefined, fallback)).toEqual({ charts: ["x"], numbers: [], decisions: [], every: null });
  });

  it("are stored under a free name and can be renamed", () => {
    const board = { charts: ["0"], numbers: [], decisions: ["tax"], every: null };
    const next = writeSavedDashboard(definition, "overview", "Overview", board);
    expect(next.dashboards).toMatchObject({ overview: { title: "Overview", charts: ["0"], decisions: ["tax"] } });
    expect((next.dashboards as typeof definition.dashboards).overview).not.toHaveProperty("every");
    expect(sameDashboard(readDashboards(next)[0]!, board)).toBe(true);
    expect(titleDashboard(definition, "short", "Für alle").dashboards).toMatchObject({ short: { title: "Für alle" }, overview: { every: 2 } });
    expect(entryName("Für alle!", ["fur_alle"], "dashboard")).toBe("fur_alle_2");
    expect(entryName("???", [], "dashboard")).toBe("dashboard");
  });

  it("follow variables that are renamed or removed, also when a chart goes away", () => {
    expect(renameVariable(definition, "money", "cash").dashboards).toMatchObject({ overview: { numbers: ["cash"] } });
    const next = removeVariables(definition, ["people"]);
    expect(next.charts).toEqual([{ y: ["money"] }]);
    // The chart of money was number 1 and is number 0 now.
    expect(next.dashboards).toMatchObject({ overview: { charts: ["0", "upper.water"], numbers: ["money"] } });
  });
});
