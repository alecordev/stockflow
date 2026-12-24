import type { Definition } from "./api";
import { nameUses, renameInExpression } from "./expression";
import { baseName } from "./names";

export type Fields = Record<string, unknown>;

export function asRecord(value: unknown): Fields {
  return typeof value === "object" && value !== null && !Array.isArray(value) ? (value as Fields) : {};
}
export const asList = (value: unknown): unknown[] => (Array.isArray(value) ? value : []);
export const asText = (value: unknown): string =>
  typeof value === "string" ? value : typeof value === "number" ? String(value) : "";

const NO_LOCALS: ReadonlySet<string> = new Set();

type Visitor = {
  /** `locals` are names that mean something else at this place, such as the inputs of a template. */
  expression: (text: string, path: string, locals: ReadonlySet<string>) => string;
  /** A place that holds only a name, such as `charts.0.y`; null removes the entry. */
  reference: (name: string, path: string) => string | null;
};

const VARIABLE_SECTIONS = ["constants", "stocks", "flows", "auxiliaries", "lookups", "data"] as const;

/** Changes the entries of a mapping; `undefined` removes one. */
function mapEntries(value: unknown, change: (item: unknown, key: string) => unknown): Fields {
  return Object.fromEntries(
    Object.entries(asRecord(value)).flatMap(([key, item]) => {
      const next = change(item, key);
      return next === undefined ? [] : [[key, next]];
    }),
  );
}

/**
 * Walks through every place of a model document where a variable can be named and returns a changed
 * copy. Renaming, deleting and "where is it used" are all built on it, so that none forgets a place.
 */
export function visitReferences(definition: Definition, visitor: Visitor): Definition {
  const result: Fields = { ...definition };
  const expression = (value: unknown, path: string, locals = NO_LOCALS) =>
    typeof value === "string" ? visitor.expression(value, path, locals) : value;
  const inFields = (item: unknown, names: readonly string[], path: string, locals = NO_LOCALS) => {
    const next = { ...asRecord(item) };
    for (const name of names) if (name in next) next[name] = expression(next[name], path, locals);
    return next;
  };
  const list = (value: unknown, path: string) =>
    asList(value).flatMap((name) => (typeof name === "string" ? (visitor.reference(name, path) ?? []) : [name]));
  const keys = (value: unknown, path: string) =>
    Object.fromEntries(
      Object.entries(asRecord(value)).flatMap(([key, item]) => {
        const next = visitor.reference(key, path);
        return next === null ? [] : [[next, item]];
      }),
    );
  const section = (name: string, change: (item: unknown, key: string, path: string) => unknown) => {
    if (name in result) result[name] = mapEntries(result[name], (item, key) => change(item, key, `${name}.${key}`));
  };
  const variables = (holder: Fields, prefix: string, locals: ReadonlySet<string>, own: boolean) => {
    const change = (name: string, visit: (item: unknown, path: string) => unknown) => {
      if (name in holder) holder[name] = mapEntries(holder[name], (item, key) => visit(item, `${prefix}${name}.${key}`));
    };
    for (const name of ["flows", "auxiliaries"]) {
      change(name, (item, path) =>
        typeof item === "object" ? inFields(item, ["equation"], path, locals) : expression(item, path, locals),
      );
    }
    change("stocks", (item, path) => {
      const next = inFields(item, ["initial", "net_flow", "noise"], path, locals);
      if (own) for (const side of ["inflows", "outflows"]) if (side in next) next[side] = list(next[side], path);
      return next;
    });
  };

  variables(result, "", NO_LOCALS, true);
  section("templates", (item, _key, path) => {
    const next = { ...asRecord(item) };
    const locals = new Set([
      ...asList(next.inputs).map(String),
      ...VARIABLE_SECTIONS.flatMap((name) => Object.keys(asRecord(next[name]))),
    ]);
    variables(next, `${path}.`, locals, false);
    return next;
  });
  section("modules", (item, _key, path) => {
    const next = { ...asRecord(item) };
    if ("inputs" in next) next.inputs = mapEntries(next.inputs, (value) => expression(value, path));
    return next;
  });
  section("agents", (item, _key, path) => {
    const next = inFields(item, ["count", "arrivals", "departures"], path);
    const locals = new Set([...Object.keys(asRecord(next.attributes)), "index", "time_in_state"]);
    if ("attributes" in next) {
      next.attributes = mapEntries(next.attributes, (value) =>
        typeof value === "object" ? inFields(value, ["initial", "rate", "next"], path, locals) : expression(value, path, locals),
      );
    }
    if (typeof next.initial_state === "object") {
      next.initial_state = mapEntries(next.initial_state, (value) => expression(value, path));
    }
    if ("transitions" in next) {
      next.transitions = asList(next.transitions).map((transition) => {
        const step = inFields(transition, ["rate", "when", "after"], path, locals);
        if ("set" in step) step.set = mapEntries(step.set, (value) => expression(value, path, locals));
        return step;
      });
    }
    return next;
  });
  section("processes", (item, _key, path) => {
    const next = inFields(item, ["arrivals"], path);
    if ("resources" in next) next.resources = mapEntries(next.resources, (value) => expression(value, path));
    next.stages = asList(next.stages).map((stage) => {
      const step = inFields(stage, ["duration", "patience"], path);
      if ("next" in step) step.next = mapEntries(step.next, (value) => expression(value, path));
      return step;
    });
    return next;
  });

  section("scenarios", (item, _key, path) => {
    const next = { ...asRecord(item) };
    if ("set" in next) next.set = keys(next.set, path);
    return next;
  });
  section("tests", (item, _key, path) => {
    if (typeof item === "string") return expression(item, path);
    const next = inFields(item, ["check"], path);
    if ("set" in next) next.set = keys(next.set, path);
    return next;
  });
  /** Position of each chart after the change; null for one that went away. */
  const positions: (number | null)[] = [];
  if ("charts" in result) {
    let count = 0;
    result.charts = asList(result.charts).flatMap((item, index) => {
      const chart = { ...asRecord(item) };
      const path = `charts.${index}`;
      chart.y = list(chart.y, path);
      if (typeof chart.x === "string" && chart.x !== "time") chart.x = visitor.reference(chart.x, path);
      const gone = chart.x === null || asList(chart.y).length === 0;
      positions.push(gone ? null : count);
      if (!gone) count += 1;
      return gone ? [] : [chart];
    });
  }

  /** Items with a `variable`, and some with `data`; an item without its variable is dropped. */
  const targets = (value: unknown, path: string) =>
    asList(value).flatMap((entry) => {
      const next = { ...asRecord(entry) };
      for (const name of ["variable", "data"]) {
        if (typeof next[name] === "string") next[name] = visitor.reference(next[name], path);
      }
      return next.variable === null || next.data === null ? [] : [next];
    });
  const analysis = (name: string, change: (next: Fields, path: string) => boolean) =>
    section(name, (item, _key, path) => {
      const next = { ...asRecord(item) };
      if ("parameters" in next) next.parameters = keys(next.parameters, path);
      const complete = change(next, path) && Object.keys(asRecord(next.parameters)).length > 0;
      return complete ? next : undefined;
    });
  analysis("sensitivity", (next, path) => {
    const before = asList(next.outputs).length;
    if ("outputs" in next) next.outputs = list(next.outputs, path);
    return before === 0 || asList(next.outputs).length > 0;
  });
  analysis("optimization", (next, path) => {
    const [kept] = targets([next], path);
    if (kept) Object.assign(next, kept);
    return kept !== undefined;
  });
  analysis("calibration", (next, path) => {
    next.observations = targets(next.observations, path);
    return asList(next.observations).length > 0;
  });
  analysis("policies", (next, path) => {
    next.objectives = targets(next.objectives, path);
    if ("constraints" in next) next.constraints = targets(next.constraints, path);
    if ("uncertain" in next) next.uncertain = keys(next.uncertain, path);
    return asList(next.objectives).length > 0;
  });
  analysis("discovery", (next, path) => {
    const [outcome] = targets([next.outcome], path);
    next.outcome = outcome;
    if ("set" in next) next.set = keys(next.set, path);
    return outcome !== undefined;
  });
  section("information", (item, _key, path) => {
    const next = { ...asRecord(item) };
    const [objective] = targets([next.objective], path);
    const uncertain = keys(next.uncertain, path);
    return objective && Object.keys(uncertain).length > 0 ? { ...next, objective, uncertain } : undefined;
  });
  const calibrations = asRecord(definition.calibration);
  section("forecasts", (item) => {
    const name = asText(asRecord(item).calibration);
    // It goes with its calibration, but one that was wrong before stays for the check to report.
    return name in calibrations && !(name in asRecord(result.calibration)) ? undefined : item;
  });

  section("rules", (item, _key, path) => {
    const next = inFields(item, ["when", "until", "at_least"], path);
    if (!("set" in next)) return next;
    const before = Object.keys(asRecord(next.set)).length;
    next.set = keys(mapEntries(next.set, (value) => expression(value, path)), path);
    return before > 0 && Object.keys(asRecord(next.set)).length === 0 ? undefined : next;
  });
  section("maps", (item, _key, path) => {
    const next = { ...asRecord(item) };
    for (const name of ["color", "size", "flows"]) {
      if (typeof next[name] === "string") next[name] = visitor.reference(next[name], path);
      if (next[name] === null && name !== "color") delete next[name];
    }
    return next.color === null ? undefined : next;
  });
  section("dashboards", (item, _key, path) => {
    const next = { ...asRecord(item) };
    for (const name of ["charts", "numbers", "decisions"]) if (name in next) next[name] = list(next[name], path);
    if ("charts" in next) {
      next.charts = asList(next.charts).flatMap((chart) => {
        if (!/^\d+$/.test(asText(chart))) return [chart];
        const place = positions[Number(chart)];
        return place === null ? [] : [place === undefined ? chart : String(place)];
      });
    }
    return next;
  });
  if ("layout" in result) result.layout = keys(result.layout, "layout");
  return result;
}

/** Replaces names in every equation, list and position; definitions keep theirs. */
function renameUses(definition: Definition, names: readonly (readonly [from: string, to: string])[]): Definition {
  return visitReferences(definition, {
    expression: (text, _path, locals) =>
      names.reduce((result, [from, to]) => (locals.has(from) ? result : renameInExpression(result, from, to)), text),
    reference: (name) => {
      const found = names.find(([from]) => baseName(name) === from);
      return found ? found[1] + name.slice(found[0].length) : name;
    },
  });
}

/** Rebuilt instead of added, so that the entry keeps its place in the document. */
const renameKey = (items: Fields, from: string, to: string): Fields =>
  Object.fromEntries(Object.entries(items).map(([key, item]) => [key === from ? to : key, item]));

/** Gives a variable another name everywhere: its section, equations, charts, analyses, layout. */
export function renameEverywhere(definition: Definition, from: string, to: string): Definition {
  // A constant that rules set has a second name, for the value in force.
  const second = isRuleTarget(definition, from) ? [[`${from}_in_force`, `${to}_in_force`] as const] : [];
  const renamed = renameUses(definition, [[from, to], ...second]);
  for (const section of VARIABLE_SECTIONS) {
    const items = asRecord(renamed[section]);
    if (from in items) renamed[section] = renameKey(items, from, to);
  }
  return renamed;
}

const isRuleTarget = (definition: Definition, constant: string) =>
  Object.values(asRecord(definition.rules)).some((rule) => constant in asRecord(asRecord(rule).set));

/** Gives a rule another name; `rule.active` and `rule_active` are both ways to write its state. */
export function renameRuleEverywhere(definition: Definition, from: string, to: string): Definition {
  const renamed = renameUses(definition, [[from, to], [`${from}.active`, `${to}.active`], [`${from}_active`, `${to}_active`]]);
  return { ...renamed, rules: renameKey(asRecord(renamed.rules), from, to) };
}

export type Use = { path: string; inEquation: boolean };

/** Every place that names a variable, without its own definition and position. */
export function findUses(definition: Definition, id: string): Use[] {
  const uses = new Map<string, Use>();
  const add = (path: string, inEquation: boolean) => {
    if (path !== "layout") uses.set(path, { path, inEquation });
  };
  visitReferences(definition, {
    expression: (text, path, locals) => {
      if (!locals.has(id) && nameUses(text).some((use) => use.name === id)) add(path, true);
      return text;
    },
    reference: (name, path) => {
      if (baseName(name) === id) add(path, false);
      return name;
    },
  });
  return [...uses.values()].filter((use) => use.path.split(".")[1] !== id || !use.inEquation);
}

/**
 * Removes a variable, the entries that only name it, and analyses that make no sense without it.
 * Equations keep the name, so that the check of the model reports each one that needs a new idea.
 */
export function removeEverywhere(definition: Definition, id: string): Definition {
  const cleaned = removeNames(definition, new Set(isRuleTarget(definition, id) ? [id, `${id}_in_force`] : [id]));
  for (const section of VARIABLE_SECTIONS) {
    const items = asRecord(cleaned[section]);
    if (!(id in items)) continue;
    cleaned[section] = Object.fromEntries(Object.entries(items).filter(([key]) => key !== id));
  }
  return cleaned;
}

/** Removes names from lists and settings, and entries that make no sense without them. */
export function removeNames(definition: Definition, names: ReadonlySet<string>): Definition {
  return visitReferences(definition, {
    expression: (text) => text,
    reference: (name) => (names.has(baseName(name)) ? null : name),
  });
}
