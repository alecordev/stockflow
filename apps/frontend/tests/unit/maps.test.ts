import { describe, expect, it } from "vitest";
import type { Definition, MapSpec } from "@/lib/api";
import { centroid, matchOutlines, outlinesFor, rankProperties, readGeoJson, rowBelow, simplifyRing } from "@/lib/geojson";
import { arrowPath, domainOf, fitProjection, largestRadius, mapChoices, mapProblems, mapScales, newMap, radiusOf, rampColor, readMap, removeEntry, ringsPath, shareOf, writeMap, type Position } from "@/lib/maps";

const frame = { width: 400, height: 300, margin: 50 };

describe("projection", () => {
  it("shortens longitudes by the cosine of the middle latitude and keeps north up", () => {
    const { to, from } = fitProjection([[0, 50], [10, 70]], "geographic", frame);
    const [west, north, east] = [to([0, 60]), to([5, 61]), to([1, 60])];
    const degree = to([5, 60])[1] - north[1];
    expect(degree).toBeGreaterThan(0);
    // At 60 degrees north a degree of longitude is half as long as one of latitude.
    expect(east[0] - west[0]).toBeCloseTo(degree / 2, 9);
    expect(from(to([3, 55])).map((value) => value.toFixed(6))).toEqual(["3.000000", "55.000000"]);
  });

  it("fills the frame up to its margin and centres what is smaller", () => {
    const { to } = fitProjection([[0, 0], [30, 10]], "plane", frame);
    expect(to([0, 0])).toEqual([50, 200]);
    expect(to([30, 10])).toEqual([350, 100]);
    expect(fitProjection([[7, 7]], "plane", frame).to([7, 7])).toEqual([200, 150]);
    expect(fitProjection([], "plane", frame).to([0, 0])).toEqual([200, 150]);
  });
});

describe("scales", () => {
  it("cover all times and scenarios, and start at zero unless values stay far from it", () => {
    expect(domainOf([[1, 5], [null, 9]])).toEqual([0, 9]);
    expect(domainOf([[80, 100]])).toEqual([80, 100]);
    expect(domainOf([[-3, 4]])).toEqual([-3, 4]);
    expect(domainOf([[-9, -1]])).toEqual([-9, 0]);
    expect(domainOf([undefined, []])).toEqual([0, 1]);
    expect(domainOf([[5, 5]])).toEqual([0, 5]);
    expect(shareOf(5, [0, 10])).toBe(0.5);
  });

  it("make the area of a circle grow with the value", () => {
    expect(radiusOf(25, 100, 20)).toBe(10);
    expect(radiusOf(-1, 100, 20)).toBe(0);
    expect(largestRadius([[0, 0], [50, 0], [400, 0]])).toBe(21);
  });

  it("mix colours between the steps of the ramp", () => {
    expect(rampColor(["#000000", "#ffffff"], 0.5)).toBe("#808080");
    expect(rampColor(["#000000", "#102030", "#ffffff"], 0.5)).toBe("#102030");
    expect(rampColor(["#000000", "#ffffff"], 7)).toBe("#ffffff");
  });

  it("keep the strongest flows when there are too many, and skip a place's flow to itself", () => {
    const flows = Array.from({ length: 70 }, (_, index) => ({ from: "a", to: "b", variable: `f${index}` }));
    const map = { places: [{ name: "a", color: "x[a]", size: null }], flows: [...flows, { from: "a", to: "a", variable: "f0" }] } as unknown as MapSpec;
    const series = Object.fromEntries([["x[a]", [2, 8]], ...flows.map((flow, index) => [flow.variable, [0, -index]])]);
    const scales = mapScales(map, [{ series }]);
    expect(scales).toMatchObject({ color: [0, 8], size: 0, flow: 69, omitted: 10 });
    expect(scales.flows.map((flow) => flow.variable)).not.toContain("f9");
  });
});

describe("arrows", () => {
  it("bend to different sides in the two directions", () => {
    const [there, back] = [arrowPath([0, 0], [100, 0], 4, [10, 10]), arrowPath([100, 0], [0, 0], 4, [10, 10])];
    const middle = (path: string) => Number(/Q[-\d.]+,([-\d.]+)/.exec(path)![1]);
    expect(Math.sign(middle(there))).toBe(-Math.sign(middle(back)));
    expect(arrowPath([1, 1], [1, 1], 4, [1, 1])).toBe("");
    expect(ringsPath([[[0, 0], [1, 0], [1, 1]]], (point) => point)).toBe("M0.0,0.0L1.0,0.0L1.0,1.0Z");
  });
});

describe("maps in a model", () => {
  const definition: Definition = {
    dimensions: { region: ["north", "south"], to: ["north", "south"], age: ["young"] },
    constants: { area: { dims: ["region"], value: 1 } },
    stocks: { ill: { dims: ["region"], initial: 1 }, all: { initial: 1 } },
    flows: { travel: { dims: ["region", "to"], equation: "1" }, ageing: { dims: ["region", "age"], equation: "1" } },
    maps: { old: { title: "Old", dimension: "region", color: "ill", places: { north: [1, 2], south: [3, 4] }, size: "ill" } },
  };

  it("offers only variables that fit the dimension", () => {
    expect(mapChoices(definition, "region")).toEqual({ values: ["ill"], flows: ["travel"] });
    expect(mapChoices(definition, "age")).toEqual({ values: [], flows: [] });
    expect(newMap(definition)).toMatchObject({ dimension: "region", color: "ill", places: { north: [0, 10], south: [0, -10] } });
  });

  it("survive reading and writing", () => {
    const draft = readMap(definition, "old");
    expect(draft).toMatchObject({ coordinates: "geographic", size: "ill", flows: "" });
    const next = writeMap(definition, "old", { ...draft, size: "", places: { ...draft.places, south: [5, 6] }, shapes: { gone: [] } });
    expect((next.maps as Record<string, unknown>).old).toEqual({
      title: "Old", dimension: "region", color: "ill", coordinates: "geographic", places: { north: [1, 2], south: [5, 6] },
    });
    expect(removeEntry(next, "maps", "old")).not.toHaveProperty("maps");
  });

  it("say what is missing", () => {
    const draft = readMap(definition, "old");
    expect(mapProblems(draft)).toEqual({});
    expect(mapProblems({ ...draft, title: " ", color: "", places: { north: [1, undefined], south: [1, 1] } })).toMatchObject({
      title: expect.any(String), color: expect.any(String), places: "Give a position to north.",
    });
    expect(mapProblems({ ...draft, places: { north: [0, 400] } }).places).toContain("Plane");
  });
});

const square = (x: number, y: number, size: number): Position[] => [[x, y], [x + size, y], [x + size, y + size], [x, y + size], [x, y]];
const feature = (name: string, coordinates: unknown, type = "Polygon") => ({ type: "Feature", properties: { NAME: name, code: 7 }, geometry: { type, coordinates } });

describe("outlines from a file", () => {
  const file = JSON.stringify({
    type: "FeatureCollection",
    features: [
      feature("São Tomé", [square(0, 0, 4), square(1, 1, 1)]),
      feature("South", [[square(10, 0, 2)], [square(20, 0, 6)]], "MultiPolygon"),
      { type: "Feature", properties: { NAME: "a point" }, geometry: { type: "Point", coordinates: [0, 0] } },
    ],
  });
  const elements = [{ name: "sao_tome", label: "sao tome" }, { name: "s", label: "South" }, { name: "west", label: "west" }];

  it("are read without the repeated last point, and matched by names without accents", () => {
    const { outlines, skipped, geographic } = readGeoJson(file);
    expect([outlines.length, skipped, geographic]).toEqual([2, 1, true]);
    expect(outlines[0]!.polygons[0]!.map((ring) => ring.length)).toEqual([4, 4]);
    expect(rankProperties(outlines, elements)[0]).toEqual({ property: "NAME", matched: 2 });
    const matches = matchOutlines(outlines, "NAME", elements);
    expect([...matches]).toEqual([["sao_tome", [0]], ["s", [1]]]);
    const { shapes, places, points } = outlinesFor(outlines, matches);
    // The place lies in the largest island.
    expect(places).toEqual({ sao_tome: [2, 2], s: [23, 3] });
    expect([shapes.sao_tome!.length, shapes.s!.length, points]).toEqual([2, 2, 16]);
  });

  it("leave the other places in a row below", () => {
    expect(rowBelow(["a", "b"], { x: [0, 10], y: [4, 12] })).toEqual({ a: [1, 9], b: [3, 9] });
    expect(rowBelow(["a"], { x: [5, 5] })).toEqual({ a: [5, 4.75] });
  });

  it("explain what is wrong with a file", () => {
    expect(() => readGeoJson("<kml/>")).toThrow("not JSON");
    expect(() => readGeoJson('{"type":"Topology"}')).toThrow("TopoJSON");
    expect(() => readGeoJson('{"type":"FeatureCollection","features":[null, {"type":"Feature","geometry":{"type":"Polygon","coordinates":[[["a"]]]}}]}')).toThrow("no areas");
    expect(readGeoJson(JSON.stringify({ type: "Polygon", coordinates: [square(500000, 4000000, 10)] })).geographic).toBe(false);
  });

  it("have the centre of mass of an L", () => {
    // Three squares of 2 x 2: the mean of their centres (1, 1), (3, 1) and (1, 3).
    const [x, y] = centroid([[[[0, 0], [4, 0], [4, 2], [2, 2], [2, 4], [0, 4]]]]);
    expect([x, y]).toEqual([5 / 3, 5 / 3]);
    expect(centroid([[[[0, 0], [0, 4], [2, 4], [2, 2], [4, 2], [4, 0]]]])).toEqual([5 / 3, 5 / 3]);
  });

  it("lose points but stay within the tolerance", () => {
    const ring = Array.from({ length: 5000 }, (_, index): Position => [Math.cos((index * 2 * Math.PI) / 5000), Math.sin((index * 2 * Math.PI) / 5000)]);
    const simple = simplifyRing(ring, 0.01);
    // A chord that stays within 0.01 of a unit circle spans at most 2 acos(0.99) = 0.283: at least 23 are needed.
    expect(simple.length).toBeGreaterThanOrEqual(23);
    expect(simple.length).toBeLessThan(60);
    const inner = simple.map(([x, y], index) => { const [a, b] = simple[(index + 1) % simple.length]!; return Math.hypot((x + a) / 2, (y + b) / 2); });
    expect(Math.min(...inner)).toBeGreaterThanOrEqual(0.99 - 1e-9);
    const outline = { properties: { n: "a" }, polygons: [[ring]] };
    expect(outlinesFor([outline, outline], new Map([["a", [0]], ["b", [1]]]), 200).points).toBeLessThanOrEqual(200);
  });
});
