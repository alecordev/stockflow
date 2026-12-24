import { describe, expect, it } from "vitest";
import { baseName, createLabelLookup, elementName, expandNames, matchSeries } from "@/lib/names";

const available = ["pop[north]", "pop[south]", "population", "total"];

describe("array names", () => {
  it("splits a name into variable and element", () => {
    expect(baseName("flow[north,adult]")).toBe("flow");
    expect(elementName("flow[north,adult]")).toBe("north,adult");
    expect(elementName("total")).toBe("");
  });

  it("prefers the exact series", () => {
    expect(matchSeries("total", available)).toEqual(["total"]);
    expect(matchSeries("pop[south]", available)).toEqual(["pop[south]"]);
  });

  it("expands a base name to its elements but not to longer names", () => {
    expect(matchSeries("pop", available)).toEqual(["pop[north]", "pop[south]"]);
  });

  it("falls back from an element to the base series", () => {
    expect(matchSeries("total[north]", available)).toEqual(["total"]);
    expect(matchSeries("missing", available)).toEqual([]);
  });

  it("removes duplicates and keeps the order", () => {
    expect(expandNames(["total", "pop[south]", "pop"], available)).toEqual(["total", "pop[south]", "pop[north]"]);
  });
});

describe("createLabelLookup", () => {
  const labels = createLabelLookup([
    { id: "pop", label: "Population", unit: "person", kind: "stock", doc: "" },
    { id: "births[north]", label: "births north", unit: "person/year", kind: "flow", doc: "" },
  ]);

  it("uses the variable, then its base, then the id", () => {
    expect(labels("births[north]")).toEqual({ label: "births north", unit: "person/year" });
    expect(labels("pop[north]")).toEqual({ label: "Population [north]", unit: "person" });
    expect(labels("heat_loss")).toEqual({ label: "heat loss", unit: "" });
  });
});
