import { describe, expect, it } from "vitest";
import type { Definition, Graph } from "@/lib/api";
import { redo, record, startHistory, undo } from "@/lib/history";
import { layoutGraph } from "@/lib/layout";
import {
  addVariable,
  arrange,
  connect,
  fixPositions,
  flowEnds,
  moveNodes,
  openLinks,
  removeVariables,
  renameVariable,
  setField,
  setFlowEnd,
  toSave,
  type End,
  type Outcome,
} from "@/lib/model-edit";
import { findUses } from "@/lib/references";
import { findItem, readGroups, structureOf, takenNames } from "@/lib/structure";

const model = (): Definition => ({
  version: 1,
  name: "m",
  constants: { rate: 0.1, birth_rate: { value: 2, unit: "1/year" } },
  stocks: {
    people: { initial: "10 * rate", inflows: ["births"] },
    workers: { initial: 5 },
    price: { initial: 1, net_flow: "rate * price", noise: "rate" },
  },
  flows: { births: "rate * people * effect(people)", deaths: { equation: "0", unit: "person/year" } },
  auxiliaries: { ratio: { equation: "people / birth_rate + pop[rate]" }, empty: "0" },
  lookups: { effect: { points: [[0, 1], [1, 0]] } },
  data: { census: { times: [0], values: [1] } },
  templates: {
    tank: { inputs: ["rate"], stocks: { water: { initial: 1, inflows: ["filling"] } }, flows: { filling: "rate * people" } },
  },
  modules: { upper: { use: "tank", inputs: { rate: "rate * 2" }, set: {} } },
  agents: {
    person: {
      count: "people",
      attributes: { age: { initial: 0, rate: "rate" } },
      states: ["well", "ill"],
      transitions: [{ from: "well", to: "ill", rate: "rate * person_ill" }],
    },
  },
  processes: { clinic: { arrivals: "rate", stages: [{ name: "visit", duration: 1 }] } },
  scenarios: { fast: { set: { rate: 1 } } },
  charts: [{ title: "A", y: ["people", "births"] }, { title: "B", kind: "phase", x: "rate", y: ["people"] }],
  sensitivity: { s: { parameters: { rate: { min: 0, max: 1 } }, outputs: ["people"] } },
  optimization: { fit: { goal: "fit", variable: "people", data: "census", parameters: { rate: [0, 1], birth_rate: [0, 1] } } },
  calibration: { c: { observations: [{ variable: "people", data: "census" }], parameters: { rate: { min: 0, max: 1 } } } },
  policies: { p: { objectives: [{ variable: "people", goal: "maximize" }], parameters: { birth_rate: [0, 1] }, uncertain: { rate: { min: 0, max: 1 } } } },
  tests: { positive: "people >= rate", other: { check: "births > 0", set: { rate: 0 } } },
  layout: { rate: [1, 2] },
});
const at = { x: 0, y: 0 };
const node = (id: string | null): End => ({ id, at });
const ok = (outcome: Outcome) => {
  if (outcome.problem !== undefined) throw new Error(outcome.problem);
  return outcome;
};

describe("renaming", () => {
  const renamed = renameVariable(model(), "rate", "speed");

  it("reaches equations, analyses, tests and positions", () => {
    expect(renamed).toMatchObject({
      constants: { speed: 0.1 },
      stocks: { people: { initial: "10 * speed" }, price: { net_flow: "speed * price", noise: "speed" } },
      flows: { births: "speed * people * effect(people)" },
      modules: { upper: { inputs: { rate: "speed * 2" } } },
      agents: { person: { attributes: { age: { rate: "speed" } }, transitions: [{ rate: "speed * person_ill" }] } },
      processes: { clinic: { arrivals: "speed" } },
      scenarios: { fast: { set: { speed: 1 } } },
      charts: [{}, { x: "speed" }],
      sensitivity: { s: { parameters: { speed: {} } } },
      optimization: { fit: { parameters: { speed: [0, 1] } } },
      calibration: { c: { parameters: { speed: {} } } },
      policies: { p: { uncertain: { speed: {} } } },
      tests: { positive: "people >= speed", other: { set: { speed: 0 } } },
      layout: { speed: [1, 2] },
    });
  });

  it("leaves subscripts, longer names and local names of templates alone", () => {
    expect(renamed).toMatchObject({
      auxiliaries: { ratio: { equation: "people / birth_rate + pop[rate]" } },
      templates: { tank: { inputs: ["rate"], flows: { filling: "rate * people" } } },
    });
    expect(renameVariable(model(), "people", "folk")).toMatchObject({
      templates: { tank: { flows: { filling: "rate * folk" } } },
      agents: { person: { count: "folk" } },
    });
  });

  it("keeps the order of variables and renames flows and tables", () => {
    const flows = renameVariable(model(), "births", "arrivals");
    expect(Object.keys(flows.flows as object)).toEqual(["arrivals", "deaths"]);
    expect(flows).toMatchObject({ stocks: { people: { inflows: ["arrivals"] } }, charts: [{ y: ["people", "arrivals"] }, {}] });
    expect(renameVariable(model(), "effect", "table")).toMatchObject({
      flows: { births: "rate * people * table(people)" },
      lookups: { table: {} },
    });
  });

  it("does not change the given document", () => {
    const original = model();
    renameVariable(original, "rate", "speed");
    expect(original).toEqual(model());
  });
});

describe("removing", () => {
  it("lists every use first", () => {
    expect(findUses(model(), "births").map((use) => use.path)).toEqual(["stocks.people", "tests.other", "charts.0"]);
    expect(findUses(model(), "deaths")).toEqual([]);
  });

  it("cleans up lists and analyses but leaves equations to the check", () => {
    const left = removeVariables(model(), ["people"]);
    expect(left.stocks).not.toHaveProperty("people");
    expect(left.charts).toEqual([{ title: "A", y: ["births"] }]);
    expect(left).toMatchObject({ sensitivity: {}, optimization: {}, calibration: {}, policies: {}, flows: { births: "rate * people * effect(people)" } });
    expect(removeVariables(model(), ["births"])).toMatchObject({ stocks: { people: { inflows: [] } } });
  });
});

describe("fields", () => {
  it("keeps the short form until another field is needed", () => {
    expect(setField(model(), "births", "equation", "1").flows).toMatchObject({ births: "1" });
    expect(setField(model(), "births", "unit", "x").flows).toMatchObject({
      births: { equation: "rate * people * effect(people)", unit: "x" },
    });
    expect(setField(model(), "birth_rate", "unit", undefined).constants).toMatchObject({ birth_rate: { value: 2 } });
  });

  it("gives new variables free names and a position", () => {
    const first = addVariable(model(), "stock", { x: 10.4, y: 20 });
    expect(first.id).toBe("new_stock");
    expect(first.definition.layout).toMatchObject({ new_stock: [10, 20] });
    expect(addVariable(first.definition, "stock", at).id).toBe("new_stock_2");
    expect(takenNames(model())).toContain("upper_water");
  });
});

describe("connecting", () => {
  it("draws a flow between stocks, and from or to the boundary", () => {
    const between = ok(connect(model(), node("people"), node("workers"), "link"));
    expect(flowEnds(between.definition, between.select!)).toEqual({ from: "people", to: "workers" });
    const out = ok(connect(model(), node("people"), node(null), "flow"));
    expect(flowEnds(out.definition, out.select!)).toEqual({ from: "people", to: null });
  });

  it("connects a cloud or an existing flow to a stock", () => {
    const cloud = ok(connect(model(), node("cloud:out:births"), node("workers"), "flow"));
    expect(flowEnds(cloud.definition, "births")).toEqual({ from: "workers", to: "people" });
    const moved = ok(connect(model(), node("births"), node("workers"), "link"));
    expect(flowEnds(moved.definition, "births")).toEqual({ from: null, to: "workers" });
    expect((moved.definition.stocks as Record<string, object>).people).toEqual({ initial: "10 * rate" });
  });

  it("refuses what the model cannot express", () => {
    expect(setFlowEnd(model(), "deaths", "from", "price").problem).toContain("net flow");
    expect(setFlowEnd(model(), "births", "from", "people").problem).toContain("same stock");
    expect(connect(model(), node("rate"), node("people"), "link").problem).toContain("Only flows");
    expect(connect(model(), node("people"), node("rate"), "link").problem).toContain("no equation");
    expect(connect(model(), node("rate"), node("workers"), "flow").problem).toContain("between stocks");
    expect(connect(model(), node("rate"), node("births"), "link").problem).toContain("already uses");
    const drained = ok(setFlowEnd(model(), "births", "from", "workers")).definition;
    expect(connect(drained, node("price"), node("births"), "flow").problem).toContain("already starts at");
  });

  it("fills an empty equation and otherwise reports a missing input", () => {
    expect(ok(connect(model(), node("rate"), node("empty"), "link")).definition).toMatchObject({ auxiliaries: { empty: "rate" } });
    const { definition, pending } = ok(connect(model(), node("birth_rate"), node("births"), "link"));
    expect(pending).toEqual({ source: "birth_rate", target: "births" });
    expect(openLinks(definition, [pending!])).toHaveLength(1);
    expect(openLinks(setField(definition, "births", "equation", "birth_rate * 2"), [pending!])).toEqual([]);
  });
});

describe("positions", () => {
  it("fixes what is shown, moves parts as a whole and arranges again", () => {
    const fixed = fixPositions(model());
    const graph = structureOf(fixed);
    expect(graph.nodes.every((item) => item.x !== null)).toBe(true);
    expect(fixed.layout).toMatchObject({ rate: [1, 2] });
    expect(fixed.layout).toHaveProperty("person_count");

    const before = graph.nodes.find((item) => item.id === "person")!;
    const moved = structureOf(moveNodes(fixed, new Map([["person", { x: before.x! + 50, y: before.y! }]])));
    expect(moved.nodes.find((item) => item.id === "person")!.x).toBeCloseTo(before.x! + 50, 0);
    expect(arrange(fixed).layout).not.toMatchObject({ rate: [1, 2] });
  });

  it("starts where the read-only diagram shows each variable", () => {
    const { layout: _layout, ...bare } = model();
    const { nodes, edges } = structureOf(bare);
    const shown = { nodes: [...nodes].reverse(), edges, loops: [] } as unknown as Graph;
    const place = layoutGraph(shown, readGroups(bare)).nodes.find((node) => node.id === "rate")!;
    expect(fixPositions(bare, shown).layout).toMatchObject({ rate: [Math.round(place.x), Math.round(place.y)] });
  });

  it("does not add a layout to a model that had none unless something was moved", () => {
    const { layout: _layout, ...bare } = model();
    const edited = setField(fixPositions(bare), "rate", "value", 3);
    expect(toSave(edited, bare, false)).toEqual(setField(bare, "rate", "value", 3));
    expect(toSave(edited, bare, true)).toHaveProperty("layout");
  });
});

describe("the diagram of a document", () => {
  it("shows parts as single nodes and what they read and give", () => {
    const definition = { ...model(), auxiliaries: { level: "upper.water + person.ill" } };
    const graph = structureOf(definition);
    const edges = graph.edges.map((edge) => `${edge.source}>${edge.target}`);
    expect(edges).toEqual(expect.arrayContaining(["upper>level", "person>level", "rate>upper", "people>person", "births>people"]));
    expect(readGroups(definition).map((group) => group.kind)).toEqual(["module", "agent", "process"]);
    expect(findItem(definition, "births")).toMatchObject({ kind: "flow", fields: { equation: expect.any(String) } });
  });

  it("gives a flow without stocks a cloud at both ends", () => {
    const graph = structureOf({ flows: { a: "1" } });
    expect(layoutGraph(graph).nodes.map((item) => item.id).sort()).toEqual(["a", "cloud:in:a", "cloud:out:a"]);
  });
});

describe("history", () => {
  it("undoes, redoes and joins typing in one field", () => {
    let history = startHistory("a");
    history = record(history, "b", "name");
    history = record(history, "bc", "name");
    history = record(history, "x");
    expect(history.past).toEqual(["a", "bc"]);
    history = undo(undo(history));
    expect([history.present, history.future]).toEqual(["a", ["bc", "x"]]);
    expect(undo(history)).toBe(history);
    expect(redo(redo(history)).present).toBe("x");
    expect(record(history, "new").future).toEqual([]);
  });
});
