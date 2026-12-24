import { describe, expect, it } from "vitest";
import type { DataPreview } from "@/lib/api";
import { buildImport, freshName, readHeading, readPoints, seriesRows, splitColumns, startForm } from "@/lib/measurements";
import { setTime } from "@/lib/model-edit";

const column = (name: string, kind: "number" | "date" | "text", values: string[] | null = null) => ({ name, kind, missing: 0, examples: [], values });
const wide: DataPreview = {
  sheets: [], sheet: null, rows: 2,
  columns: [column("date", "date"), column("Cases (person)", "number"), column("beds", "number")],
  preview: [["2020-03-04", "1", "2"]],
  suggestion: { time: "date", series: ["Cases (person)", "beds"] },
  warnings: [],
};
const long: DataPreview = { ...wide, sheet: "Data", columns: [column("day", "number"), column("region", "text", ["north", "south"]), column("cases", "number")], suggestion: { time: "day", series: ["cases"] } };
const model = { time: { unit: "day" }, stocks: { cases: { initial: 1 } }, data: { beds: { times: [0], values: [1] } } };

describe("naming imported series", () => {
  it("makes names that are free and allowed in equations", () => {
    expect(freshName("Cases per day", new Set())).toBe("cases_per_day");
    expect(freshName("cases", new Set(["cases"]))).toBe("cases_2");
    expect(freshName("time", new Set())).toBe("observed_time");
    expect(freshName("2020", new Set())).toMatch(/^_2020$/);
    expect(freshName("%", new Set())).toBe("series");
  });
  it("reads the unit from a heading", () => {
    expect(readHeading("Cases (person/day)")).toEqual({ label: "Cases", unit: "person/day" });
    expect(readHeading("Level [m]")).toEqual({ label: "Level", unit: "m" });
    expect(readHeading("(a)")).toEqual({ label: "(a)", unit: "" });
  });
});

describe("the import form", () => {
  it("starts with what the file suggests", () => {
    const form = startForm(wide, model);
    expect(form).toMatchObject({ time: "date", split: "", origin: "2020-03-04", unit: "" });
    expect(form.rows.map((row) => [row.name, row.unit])).toEqual([["cases_2", "person"], ["beds_2", ""]]);
  });
  it("makes one series for each part of a long table", () => {
    expect(splitColumns(long).map((item) => item.name)).toEqual(["region"]);
    const form = { ...startForm(long, {}), split: "region", rows: seriesRows(long, ["cases"], "region", {}) };
    expect(form.rows.map((row) => row.name)).toEqual(["cases_north", "cases_south"]);
    form.rows[1]!.included = false;
    expect(buildImport(form, long, {}).options).toEqual({
      sheet: "Data", time: "day", split: "region", missing: "skip", duplicates: "error",
      series: [{ column: "cases", name: "cases_north", label: "cases, north", mode: "linear", split_value: "north" }],
    });
  });
  it("sends the calendar only when the model has none", () => {
    const form = startForm(wide, model);
    expect(buildImport(form, wide, model).options).toMatchObject({ origin: "2020-03-04" });
    expect(buildImport(form, wide, model).options).not.toHaveProperty("unit");
    expect(buildImport({ ...form, origin: "" }, wide, model).options).not.toHaveProperty("origin");
    const dated = { ...model, time: { unit: "day", origin: "2020-01-01" } };
    expect(buildImport(startForm(wide, dated), wide, dated).options).not.toHaveProperty("origin");
    expect(buildImport(form, wide, { time: { unit: "season" } }).problem).toMatch(/season/);
  });
  it("may replace a data series, but no other variable", () => {
    const form = startForm(wide, model);
    const named = (name: string) => buildImport({ ...form, rows: [{ ...form.rows[0]!, name }] }, wide, model).problem;
    expect(named("beds")).toBeNull();
    expect(named("cases")).toMatch(/already exists/);
    expect(named("two words")).toMatch(/letters/);
    const twice = form.rows.map((row) => ({ ...row, name: "same" }));
    expect(buildImport({ ...form, rows: twice }, wide, model).problem).toMatch(/already exists/);
    expect(buildImport({ ...form, rows: [] }, wide, model).problem).toMatch(/at least one/);
    expect(buildImport({ ...form, rows: [{ ...form.rows[0]!, factor: undefined }] }, wide, model).problem).toMatch(/factor/);
  });
});

describe("points in the text of a model", () => {
  const points = [{ time: "2020-03-01", value: 10 }, { time: "2020-03-08", value: 20.5 }];
  it("reads all three formats as the server writes them", () => {
    const yaml = "name: x\ndata:\n  other: {times: [1], values: [2]}\n  cases: {label: Cases, times: ['2020-03-01', '2020-03-08'], values: [10, 20.5]}\nflows:\n  a: 1\n";
    const toml = '[data]\nother = {times = [1.0], values = [2.0]}\ncases = {label = "Cases", times = ["2020-03-01", "2020-03-08"], values = [10.0, 20.5]}\n';
    const json = JSON.stringify({ data: { cases: { times: ["2020-03-01", "2020-03-08"], values: [10, 20.5] } } });
    expect(readPoints(yaml, "yaml", "cases")).toEqual(points);
    expect(readPoints(toml, "toml", "cases")).toEqual(points);
    expect(readPoints(json, "json", "cases")).toEqual(points);
  });
  it("reads lists with one item on each line", () => {
    const yaml = "data:\n  cases:\n    times:\n      - 2020-03-01\n      - 2020-03-08 # late\n    values:\n      - 10\n      - 20.5\n";
    expect(readPoints(yaml, "yaml", "cases")).toEqual(points);
    const toml = '[data.cases]\ntimes = [\n  "2020-03-01",\n  "2020-03-08",\n]\nvalues = [10, 20.5]\n';
    expect(readPoints(toml, "toml", "cases")).toEqual(points);
  });
  it("gives up rather than draw something wrong", () => {
    expect(readPoints("flows:\n  cases: {times: [1], values: [2]}\n", "yaml", "cases")).toEqual([]);
    expect(readPoints("data:\n  cases: {times: [1, 2], values: [2]}\n", "yaml", "cases")).toEqual([]);
    expect(readPoints("data:\n  cases: {times: [1], values: [&x 2]}\n", "yaml", "cases")).toEqual([]);
    expect(readPoints("{", "json", "cases")).toEqual([]);
  });
});

describe("time settings of a model", () => {
  it("sets a calendar and leaves out what is empty", () => {
    const dated = setTime({ time: { stop: 5 } }, "origin", "2020-03-01");
    expect(dated).toEqual({ time: { stop: 5, origin: "2020-03-01" } });
    expect(setTime(dated, "origin", "")).toEqual({ time: { stop: 5 } });
    expect(setTime({}, "unit", "day")).toEqual({ time: { unit: "day" } });
  });
});
