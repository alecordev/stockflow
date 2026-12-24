import type { Definition, Graph, GraphEdge, Kind } from "./api";
import { namesIn, nameUses } from "./expression";
import type { DiagramGraph } from "./layout";
import { humanize } from "./names";
import { asList, asRecord, asText, type Fields } from "./references";
import { activeName, computedVariables, inForceName, readRules, ruleTargets, withValuesInForce } from "./rules";

export type VariableKind = Exclude<Kind, "agent" | "process">;
export type GroupKind = "module" | "agent" | "process";

export const SECTIONS: Record<VariableKind, string> = {
  stock: "stocks",
  flow: "flows",
  auxiliary: "auxiliaries",
  constant: "constants",
  lookup: "lookups",
  data: "data",
};
const KINDS = Object.entries(SECTIONS) as [VariableKind, string][];
const MAIN_FIELD: Record<VariableKind, string> = {
  stock: "initial",
  flow: "equation",
  auxiliary: "equation",
  constant: "value",
  lookup: "points",
  data: "values",
};

/** A variable with its shorthand expanded: `births: rate * people` becomes `{equation: ...}`. */
export function expandItem(kind: VariableKind, item: unknown): Fields {
  return typeof item === "object" && item !== null && !Array.isArray(item)
    ? (item as Fields)
    : { [MAIN_FIELD[kind]]: item };
}

export type Item = { id: string; kind: VariableKind; fields: Fields };

export function findItem(definition: Definition, id: string): Item | null {
  for (const [kind, section] of KINDS) {
    const items = asRecord(definition[section]);
    if (Object.hasOwn(items, id)) return { id, kind, fields: expandItem(kind, items[id]) };
  }
  return null;
}

export function listItems(definition: Definition): Item[] {
  return KINDS.flatMap(([kind, section]) =>
    Object.entries(asRecord(definition[section])).map(([id, item]) => ({ id, kind, fields: expandItem(kind, item) })),
  );
}

/** Modules, populations and processes: parts whose variables carry the name of the part. */
export type Group = { id: string; label: string; kind: GroupKind; members: string[]; detail: string };

export function readGroups(definition: Definition): Group[] {
  const templates = asRecord(definition.templates);
  const label = (id: string, item: Fields) => asText(item.label) || humanize(id);
  const modules = Object.entries(asRecord(definition.modules)).map<Group>(([id, raw]) => {
    const item = asRecord(raw);
    const template = asRecord(templates[asText(item.use)]);
    const names = [
      ...asList(template.inputs).map(String),
      ...KINDS.flatMap(([, section]) => Object.keys(asRecord(template[section]))),
    ];
    return {
      id,
      label: label(id, item),
      kind: "module",
      members: names.map((name) => `${id}_${name}`),
      detail: `Uses the template ${humanize(asText(item.use))}`,
    };
  });
  const agents = Object.entries(asRecord(definition.agents)).map<Group>(([id, raw]) => {
    const item = asRecord(raw);
    const states = asList(item.states).map(String);
    const moves = asList(item.transitions).map((step) => `${asText(asRecord(step).from)}_to_${asText(asRecord(step).to)}`);
    const attributes = Object.keys(asRecord(item.attributes)).flatMap((name) => [`mean_${name}`, `total_${name}`]);
    return {
      id,
      label: label(id, item),
      kind: "agent",
      members: [...new Set(["count", ...states, ...attributes, ...moves])].map((name) => `${id}_${name}`),
      detail: `${asText(item.count) || "100"} agents${states.length > 0 ? `, states ${states.map(humanize).join(", ")}` : ""}`,
    };
  });
  const processes = Object.entries(asRecord(definition.processes)).map<Group>(([id, raw]) => {
    const item = asRecord(raw);
    const stages = asList(item.stages).map((stage) => asText(asRecord(stage).name));
    const names = [
      ...["arrived", "completed", "abandoned", "in_system", "mean_duration"],
      ...stages.flatMap((stage) => [`${stage}_queue`, `${stage}_busy`, `${stage}_wait`]),
      ...Object.keys(asRecord(item.resources)).map((name) => `${name}_use`),
    ];
    return {
      id,
      label: label(id, item),
      kind: "process",
      members: names.map((name) => `${id}_${name}`),
      detail: `Stages ${stages.map(humanize).join(", ")}`,
    };
  });
  return [...modules, ...agents, ...processes];
}

/** Every name that a new variable cannot have. */
export function takenNames(definition: Definition): Set<string> {
  return new Set([
    ...listItems(definition).map((item) => item.id),
    ...readGroups(definition).flatMap((group) => [group.id, ...group.members]),
    ...Object.keys(asRecord(definition.dimensions)),
    ...readRules(definition).flatMap((rule) => [rule.id, activeName(rule.id)]),
    ...[...ruleTargets(definition).keys()].map(inForceName),
  ]);
}

/** Expressions of a variable that other variables can influence. */
export function expressionsOf({ kind, fields }: Item): string[] {
  const names = kind === "stock" ? ["initial", "net_flow", "noise"] : kind === "flow" || kind === "auxiliary" ? ["equation"] : [];
  return names.map((name) => asText(fields[name])).filter(Boolean);
}

/** Text of a whole mapping, enough to find the names that a module or process reads. */
function textsIn(value: unknown): string[] {
  if (typeof value === "string") return [value];
  if (typeof value !== "object" || value === null) return [];
  return Object.values(value).flatMap(textsIn);
}

function readPoint(value: unknown): { x: number; y: number } | null {
  const [x, y] = asList(value);
  return typeof x === "number" && typeof y === "number" ? { x, y } : null;
}

/** Centre of a part: the middle of its members that have a position. */
export function groupCentre(group: Group, layout: Fields): { x: number; y: number } | null {
  const points = group.members.flatMap((id) => readPoint(layout[id]) ?? []);
  if (points.length === 0) return null;
  const middle = (axis: "x" | "y") => {
    const values = points.map((point) => point[axis]);
    return (Math.min(...values) + Math.max(...values)) / 2;
  };
  return { x: middle("x"), y: middle("y") };
}

/**
 * The diagram of a document that is being edited, derived here so that it follows every keystroke.
 * Parts such as modules are one node each. Polarities come from `known`, the graph that the server
 * computed for the saved model, as long as the target's equation is unchanged. What rules compute is
 * shown as variables too, and equations read the value in force of a constant that a rule sets.
 */
export function structureOf(definition: Definition, known?: Graph): DiagramGraph {
  const layout = asRecord(definition.layout);
  const items = listItems(definition);
  const groups = readGroups(definition);
  const computed = computedVariables(definition);
  const targets = ruleTargets(definition);
  const ids = new Set([...items, ...computed].map((item) => item.id));
  const owner = new Map(groups.flatMap((group) => [[group.id, group.id], ...group.members.map((name) => [name, group.id])] as [string, string][]));
  for (const { id } of readRules(definition)) owner.set(id, activeName(id));
  const resolve = (name: string) => (ids.has(name) ? name : (owner.get(name) ?? null));

  const equations = new Map(known?.nodes.map((node) => [node.id, node.equation]));
  const signs = new Map(known?.edges.map((edge) => [`${edge.source}>${edge.target}`, edge.polarity]));
  const edges = new Map<string, GraphEdge>();
  /** `own` is the constant whose plain value counts here; `true` stands for all, as at the start of a run. */
  const influence = (expression: string, target: string, unchanged: boolean, own: string | true | null = null) => {
    for (const { name } of nameUses(expression)) {
      const source = targets.has(name) && own !== true && own !== name ? inForceName(name) : resolve(name);
      if (source === null || source === target) continue;
      const key = `${source}>${target}`;
      if (edges.has(key)) continue;
      edges.set(key, { source, target, type: "influence", polarity: (unchanged && signs.get(key)) || "?" });
    }
  };

  for (const item of items) {
    if (item.kind !== "stock") continue;
    for (const flow of asList(item.fields.inflows).map(String)) {
      if (ids.has(flow)) edges.set(`${flow}>${item.id}`, { source: flow, target: item.id, type: "flow", polarity: "+" });
    }
    for (const flow of asList(item.fields.outflows).map(String)) {
      if (ids.has(flow)) edges.set(`${item.id}>${flow}`, { source: item.id, target: flow, type: "flow", polarity: "-" });
    }
  }
  for (const item of items) {
    const unchanged = item.kind === "stock" || equations.get(item.id) === withValuesInForce(asText(item.fields.equation), targets);
    if (item.kind === "stock") influence(asText(item.fields.initial), item.id, unchanged, true);
    const { initial: _initial, ...changing } = item.fields;
    for (const expression of expressionsOf({ ...item, fields: changing })) influence(expression, item.id, unchanged);
  }
  for (const { id, equation, reads } of computed) {
    for (const { text, own } of reads) influence(text, id, equations.get(id) === equation, own);
  }
  for (const [section, pick] of [
    ["modules", (item: Fields) => item.inputs],
    ["agents", (item: Fields) => [item.count, item.arrivals, item.departures, item.attributes, item.transitions]],
    ["processes", (item: Fields) => [item.arrivals, item.resources, item.stages]],
  ] as const) {
    for (const [id, item] of Object.entries(asRecord(definition[section]))) {
      for (const text of textsIn(pick(asRecord(item)))) influence(text, id, false);
    }
  }

  return {
    nodes: [
      ...items.map(({ id, kind, fields }) => ({
        id,
        kind,
        label: asText(fields.label) || humanize(id),
        unit: asText(fields.unit),
        doc: asText(fields.doc),
        equation: asText(fields.equation),
        x: readPoint(layout[id])?.x ?? null,
        y: readPoint(layout[id])?.y ?? null,
      })),
      ...computed.map(({ id, label, unit, doc, equation }) => ({
        id,
        kind: "auxiliary" as const,
        label,
        unit,
        doc,
        equation,
        x: readPoint(layout[id])?.x ?? null,
        y: readPoint(layout[id])?.y ?? null,
        computed: true,
      })),
      ...groups.map((group) => {
        const centre = groupCentre(group, layout);
        const { id, label, kind, detail } = group;
        return { id, label, kind, unit: "", doc: detail, equation: "", x: centre?.x ?? null, y: centre?.y ?? null, part: true };
      }),
    ],
    edges: [...edges.values()],
    loops: [],
    openFlows: true,
  };
}

/** True when an equation of `target` reads `source`. */
export function reads(definition: Definition, target: string, source: string): boolean {
  const item = findItem(definition, target);
  return item !== null && expressionsOf(item).some((expression) => namesIn(expression).includes(source));
}
