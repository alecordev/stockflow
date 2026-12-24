import { describe, expect, it } from "vitest";
import type { Definition, Graph } from "@/lib/api";
import { addInfluence, addRule, removeRule, removeVariables, renameRule, renameVariable, setRuleField } from "@/lib/model-edit";
import { activePeriods, computedVariables, conditionInWords, readRules, ruleInWords, ruleIssues, ruleSpans, ruleStates } from "@/lib/rules";
import { structureOf, takenNames } from "@/lib/structure";

const model = (): Definition => ({
  time: { unit: "day" },
  constants: { contacts: { value: 10, label: "Contacts a day" }, trigger: 500, release: 100, table: { dims: ["a"], value: [1, 2] } },
  stocks: { infected: { initial: "contacts", inflows: ["infection"] } },
  flows: { infection: "contacts * infected" },
  auxiliaries: { note: "distancing.active + 1" },
  rules: {
    distancing: { when: "infected > trigger", until: "infected < release", at_least: 14, set: { contacts: "contacts / 2" } },
  },
  charts: [{ y: ["infected"] }, { y: ["distancing_active", "contacts_in_force"] }],
  layout: { distancing_active: [1, 2], contacts_in_force: [3, 4], infected: [5, 6] },
});

describe("rules in words", () => {
  it("names variables by their labels and adds the values of constants", () => {
    expect(conditionInWords("infected>trigger and time >= 3", model())).toBe("infected is above trigger (500) and time is at least 3");
    const [rule] = readRules(model());
    expect(ruleInWords(rule!, model())).toEqual({
      when: "Starts when infected is above trigger (500)",
      until: "Ends when infected is below release (100), after at least 14 day",
      set: ["Contacts a day is Contacts a day (10) / 2 instead of 10"],
    });
    expect(ruleInWords({ ...rule!, until: null, atLeast: null }, model()).until).toBe("Ends when that no longer holds");
  });
});

describe("what rules compute", () => {
  it("has the equations of the engine", () => {
    const [state, value] = computedVariables(model());
    expect(state).toMatchObject({ id: "distancing_active", equation: "latch(infected > trigger, infected < release, 14)", rules: ["distancing"] });
    expect(value).toMatchObject({ id: "contacts_in_force", equation: "((contacts / 2) if distancing_active > 0 else contacts)", constant: "contacts" });
  });

  it("stands in the diagram, and equations read the value in force", () => {
    const known: Graph = {
      nodes: [{ id: "infection", label: "", kind: "flow", unit: "", doc: "", equation: "contacts_in_force * infected", x: null, y: null }],
      edges: [{ source: "contacts_in_force", target: "infection", type: "influence", polarity: "+" }],
      loops: [],
    };
    const graph = structureOf(model(), known);
    const edges = graph.edges.filter((edge) => edge.type === "influence").map((edge) => `${edge.source}>${edge.target}${edge.polarity}`);
    expect(graph.nodes.filter((node) => node.computed).map((node) => [node.id, node.x])).toEqual([["distancing_active", 1], ["contacts_in_force", 3]]);
    expect(edges.sort()).toEqual([
      "contacts>contacts_in_force?",
      "contacts>infected?",
      "contacts_in_force>infection+",
      "distancing_active>contacts_in_force?",
      "distancing_active>note?",
      "infected>distancing_active?",
      "infected>infection?",
      "release>distancing_active?",
      "trigger>distancing_active?",
    ]);
  });

  it("cannot be connected or taken as a name", () => {
    expect([...takenNames(model())]).toEqual(expect.arrayContaining(["distancing", "distancing_active", "contacts_in_force"]));
    expect(addInfluence(model(), "infected", "distancing_active").problem).toContain("edit the rule");
    expect(addInfluence(model(), "distancing_active", "note").problem).toContain("distancing.active");
    expect(addInfluence(model(), "contacts_in_force", "note").problem).toContain("Use contacts itself");
  });
});

describe("editing rules", () => {
  it("adds a rule that never starts, for a constant with one value", () => {
    const added = addRule(model(), "trigger");
    if (added.problem !== undefined) throw new Error(added.problem);
    expect(added.select).toBe("new_rule_active");
    expect(added.definition.rules).toMatchObject({ new_rule: { when: "0", set: { trigger: 500 } } });
    // Its state stands clear of the variables that have a place.
    const layout = Object.entries(added.definition.layout as Record<string, [number, number]>);
    const [, [x, y]] = layout.find(([id]) => id === "new_rule_active")!;
    for (const [id, [a, b]] of layout) if (id !== "new_rule_active") expect(Math.abs(a - x) >= 110 || Math.abs(b - y) >= 60).toBe(true);
    expect(addRule({ constants: { table: { dims: ["a"], value: [1] } } }).problem).toContain("Add a constant");
  });

  it("renames a rule and a constant with everything that is made of them", () => {
    const rule = renameRule(model(), "distancing", "lockdown");
    expect(rule).toMatchObject({ auxiliaries: { note: "lockdown.active + 1" }, layout: { lockdown_active: [1, 2] } });
    expect(rule.rules).toHaveProperty("lockdown");
    expect((rule.charts as { y: string[] }[])[1]!.y).toEqual(["lockdown_active", "contacts_in_force"]);
    const constant = renameVariable(model(), "contacts", "meetings");
    expect(constant).toMatchObject({
      rules: { distancing: { set: { meetings: "meetings / 2" } } },
      charts: [{ y: ["infected"] }, { y: ["distancing_active", "meetings_in_force"] }],
      layout: { meetings_in_force: [3, 4] },
    });
  });

  it("removes a rule with its chart entries and positions, and leaves equations for the check", () => {
    const next = removeRule(model(), "distancing");
    expect(next).not.toHaveProperty("rules");
    expect(next).toMatchObject({ auxiliaries: { note: "distancing.active + 1" }, charts: [{ y: ["infected"] }], layout: { infected: [5, 6] } });
    expect(Object.keys(next.layout as object)).toEqual(["infected"]);
  });

  it("drops a rule whose last constant is deleted, and positions that lost their variable", () => {
    const without = removeVariables(model(), ["contacts"]);
    expect(without.rules).toEqual({});
    expect(Object.keys(without.layout as object)).toEqual(["infected"]);
    const other = setRuleField(model(), "distancing", "set", { trigger: 1 });
    expect(Object.keys(other.layout as object)).toEqual(["distancing_active", "infected"]);
    expect(setRuleField(model(), "distancing", "until", undefined).rules).toEqual({
      distancing: { when: "infected > trigger", at_least: 14, set: { contacts: "contacts / 2" } },
    });
  });

  it("finds problems under the rule and under the variables that it becomes", () => {
    const [rule] = readRules(model());
    const paths = ["rules.distancing.when", "rules.distancing2", "auxiliaries.distancing_active", "auxiliaries.contacts_in_force", "auxiliaries.note"];
    const found = ruleIssues(paths.map((path) => ({ path, message: "" })), rule!);
    expect(found.map((issue) => issue.path)).toEqual([paths[0], paths[2], paths[3]]);
  });
});

describe("active periods", () => {
  it("end at the first saved time at which the rule is off", () => {
    expect(activePeriods([0, 1, 2, 3, 4, 5], [0, 1, 1, 0, 0, 1])).toEqual([{ from: 1, to: 3 }, { from: 5, to: 5 }]);
    expect(activePeriods([0, 1], [null, 0])).toEqual([]);
  });

  it("come only from variables that the engine made for rules", () => {
    const variable = (id: string, label: string) => ({ id, label, unit: "", kind: "auxiliary" as const, doc: "" });
    const result = { time: { unit: "", values: [0, 1, 2], dates: null }, variables: [variable("a_active", "Stay home: active"), variable("b_active", "b active")] };
    expect(ruleStates(result).map(({ id }) => id)).toEqual(["a_active"]);
    expect(ruleSpans(result, { series: { a_active: [0, 1, 1], b_active: [1, 1, 1] } })).toEqual([{ name: "Stay home", from: 1, to: 2 }]);
  });
});
