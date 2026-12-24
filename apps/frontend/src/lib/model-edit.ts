import type { Definition, Graph } from "./api";
import { isPlaceholder } from "./expression";
import { blockAround, layoutGraph, type Point } from "./layout";
import { humanize } from "./names";
import {
  asList,
  asRecord,
  asText,
  removeEverywhere,
  removeNames,
  renameEverywhere,
  renameRuleEverywhere,
  type Fields,
} from "./references";
import { activeName, computedVariables, constantValue, inForceName, readRules, ruleTargets, type Computed } from "./rules";
import {
  expandItem,
  findItem,
  groupCentre,
  reads,
  readGroups,
  SECTIONS,
  structureOf,
  takenNames,
  type VariableKind,
} from "./structure";

/** Editing operations of the diagram. Each returns a new document and leaves the given one alone. */

export type NewKind = "stock" | "flow" | "auxiliary" | "constant" | "lookup";
export type Link = { source: string; target: string };
/** An end of a dragged connection: a node, or a free place that becomes a cloud. */
export type End = { id: string | null; at: Point };
export type Outcome =
  | { definition: Definition; select?: string; pending?: Link; problem?: undefined }
  | { problem: string };

const NEW_ITEMS: Record<NewKind, unknown> = {
  stock: { initial: 0 },
  flow: "0",
  auxiliary: "0",
  constant: 1,
  lookup: { points: [[0, 0], [1, 1]] },
};

const rounded = ({ x, y }: Point) => [Math.round(x), Math.round(y)];

function withItem(definition: Definition, kind: VariableKind, id: string, item: unknown): Definition {
  const section = SECTIONS[kind];
  return { ...definition, [section]: { ...asRecord(definition[section]), [id]: item } };
}

export function freeName(definition: Definition, wanted: string): string {
  const taken = takenNames(definition);
  if (!taken.has(wanted)) return wanted;
  let number = 2;
  while (taken.has(`${wanted}_${number}`)) number += 1;
  return `${wanted}_${number}`;
}

export function addVariable(definition: Definition, kind: NewKind, at: Point): { definition: Definition; id: string } {
  const id = freeName(definition, kind === "lookup" ? "new_table" : `new_${kind}`);
  const placed = moveNodes(withItem(definition, kind, id, NEW_ITEMS[kind]), new Map([[id, at]]));
  return { definition: placed, id };
}

/** Sets or, with `undefined`, removes one field; a shorthand becomes a mapping when it has to. */
export function setField(definition: Definition, id: string, field: string, value: unknown): Definition {
  const item = findItem(definition, id);
  if (!item) return definition;
  const raw = asRecord(definition[SECTIONS[item.kind]])[id];
  const isShort = typeof raw !== "object" || raw === null || Array.isArray(raw);
  if (isShort && Object.keys(expandItem(item.kind, raw))[0] === field && value !== undefined) {
    return withItem(definition, item.kind, id, value);
  }
  const fields: Fields = { ...item.fields };
  if (value === undefined) delete fields[field];
  else fields[field] = value;
  return withItem(definition, item.kind, id, fields);
}

/** Changes one setting of the time axis; an empty one is left out of the file. */
export function setTime(definition: Definition, field: string, value: string | number | undefined): Definition {
  const time: Fields = { ...asRecord(definition.time) };
  if (value === undefined || value === "") delete time[field];
  else time[field] = value;
  return { ...definition, time };
}

export type FlowEnds = { from: string | null; to: string | null };

export function flowEnds(definition: Definition, flow: string): FlowEnds {
  const holding = (side: "inflows" | "outflows") =>
    Object.entries(asRecord(definition.stocks)).find(([, stock]) => asList(asRecord(stock)[side]).includes(flow))?.[0] ?? null;
  return { from: holding("outflows"), to: holding("inflows") };
}

/** Connects one end of a flow to a stock, or to a cloud with `null`. */
export function setFlowEnd(definition: Definition, flow: string, end: keyof FlowEnds, stock: string | null): Outcome {
  const side = end === "from" ? "outflows" : "inflows";
  const target = stock === null ? null : asRecord(asRecord(definition.stocks)[stock]);
  if (target?.net_flow !== undefined) {
    return { problem: `${humanize(stock!)} uses a net flow equation. Remove it before connecting flows.` };
  }
  if (stock !== null && flowEnds(definition, flow)[end === "from" ? "to" : "from"] === stock) {
    return { problem: "A flow cannot start and end at the same stock." };
  }
  const stocks = Object.fromEntries(
    Object.entries(asRecord(definition.stocks)).map(([id, raw]) => {
      const fields = asRecord(raw);
      const without = asList(fields[side]).filter((name) => name !== flow);
      const next = id === stock ? [...without, flow] : without;
      if (id !== stock && without.length === asList(fields[side]).length) return [id, raw];
      const { [side]: _old, ...rest } = fields;
      return [id, next.length > 0 ? { ...rest, [side]: next } : rest];
    }),
  );
  return { definition: { ...definition, stocks }, select: flow };
}

function addFlow(definition: Definition, from: End, to: End): Outcome {
  const middle = { x: (from.at.x + to.at.x) / 2, y: (from.at.y + to.at.y) / 2 };
  const added = addVariable(definition, "flow", middle);
  let current = added.definition;
  for (const [end, { id }] of [["from", from], ["to", to]] as const) {
    if (id === null) continue;
    const outcome = setFlowEnd(current, added.id, end, id);
    if (outcome.problem !== undefined) return outcome;
    current = outcome.definition;
  }
  return { definition: current, select: added.id };
}

/** The end of a flow that a cloud stands for: `cloud:in:deaths` is where deaths go. */
function readCloud(id: string | null): { flow: string; end: keyof FlowEnds } | null {
  const match = /^cloud:(in|out):(.+)$/.exec(id ?? "");
  return match ? { flow: match[2]!, end: match[1] === "in" ? "to" : "from" } : null;
}

/** Makes `target` depend on `source`: fills an empty equation, else reports a missing input. */
export function addInfluence(definition: Definition, source: string, target: string): Outcome {
  const from = findItem(definition, source);
  const to = findItem(definition, target);
  if (source === target) return { problem: "Connect two different variables." };
  const computed = new Map(computedVariables(definition).map((item) => [item.id, item]));
  if (computed.has(target)) return { problem: "A rule computes this. Select it and edit the rule." };
  if (computed.has(source)) return { problem: hintForComputed(computed.get(source)!) };
  if (!from) return { problem: "Write names such as part.variable in the equation to use a value of a part." };
  if (!to) return { problem: "What a part reads is set in the source." };
  if (to.kind === "stock") {
    return { problem: `Only flows change a stock. Use ${humanize(source)} in a flow, or in the initial value.` };
  }
  if (to.kind !== "flow" && to.kind !== "auxiliary") {
    return { problem: `${humanize(target)} has no equation, so nothing can influence it.` };
  }
  if (reads(definition, target, source)) return { problem: `${humanize(target)} already uses ${humanize(source)}.` };
  if (isPlaceholder(asText(to.fields.equation)) && from.kind !== "lookup") {
    return { definition: setField(definition, target, "equation", source), select: target };
  }
  return { definition, select: target, pending: { source, target } };
}

const hintForComputed = ({ constant, rules }: Computed) =>
  constant === null
    ? `Write ${rules[0]}.active in the equation. It is 1 while the rule is active, else 0.`
    : `Use ${humanize(constant)} itself. Equations take the value in force without being told.`;

/**
 * What dragging from one place to another means. With the flow tool, or between two stocks, it is a
 * flow; a cloud that is dragged onto a stock gives its flow that end; anything else is an influence.
 */
export function connect(definition: Definition, from: End, to: End, tool: "flow" | "link"): Outcome {
  const kindOf = (id: string | null) => (id === null ? null : (findItem(definition, id)?.kind ?? "part"));
  const [start, finish] = [kindOf(from.id), kindOf(to.id)];
  const [startCloud, finishCloud] = [readCloud(from.id), readCloud(to.id)];
  if (from.id !== null && from.id === to.id) return { problem: "Drag to another variable." };

  if (startCloud && finish === "stock") return setFlowEnd(definition, startCloud.flow, startCloud.end, to.id);
  if (finishCloud && start === "stock") return setFlowEnd(definition, finishCloud.flow, finishCloud.end, from.id);
  if (start === "flow" && finish === "stock") return setFlowEnd(definition, from.id!, "to", to.id);
  if (start === "stock" && finish === "stock") return addFlow(definition, from, to);
  if (tool === "flow") {
    if (start === "stock" && finish === "flow") {
      const drained = flowEnds(definition, to.id!).from;
      if (drained === null) return setFlowEnd(definition, to.id!, "from", from.id);
      // Easily hit by accident on the way to an empty place, so an existing connection is safe.
      return { problem: `${humanize(to.id!)} already starts at ${humanize(drained)}. Change its start in the properties.` };
    }
    const fits = (kind: string | null, cloud: unknown) => kind === null || kind === "stock" || cloud !== null;
    if (!fits(start, startCloud) || !fits(finish, finishCloud)) {
      return { problem: "A flow runs between stocks, or between a stock and an empty place." };
    }
    return addFlow(definition, startCloud ? { ...from, id: null } : from, finishCloud ? { ...to, id: null } : to);
  }
  if (from.id === null || to.id === null || startCloud || finishCloud) return { problem: "Drag from one variable to another." };
  return addInfluence(definition, from.id, to.id);
}

export { renameEverywhere as renameVariable };

/** Constants that a rule can set: those with one value. */
export const settableConstants = (definition: Definition): string[] =>
  Object.keys(asRecord(definition.constants)).filter((id) => constantValue(definition, id) !== null);

/** A new rule that never starts until its condition is written. It sets `constant`, or the first one that it can. */
export function addRule(definition: Definition, constant?: string): Outcome {
  const target = constant ?? settableConstants(definition)[0];
  if (target === undefined) return { problem: "A rule changes constants. Add a constant first." };
  const id = freeName(definition, "new_rule");
  const rule = { when: "0", set: { [target]: constantValue(definition, target) ?? 0 } };
  const next = { ...definition, rules: { ...asRecord(definition.rules), [id]: rule } };
  return { definition: placeApart(next, definition), select: activeName(id) };
}

/** Gives new nodes a place that no other node covers. Without any positions the layout does this by itself. */
function placeApart(next: Definition, before: Definition): Definition {
  const old = asRecord(before.layout);
  if (Object.keys(old).length === 0) return next;
  const taken = Object.values(old).map((at) => asList(at) as [number, number]);
  const layout = asRecord(fixPositions(next).layout);
  const places = new Map<string, Point>();
  for (const [id, at] of Object.entries(layout)) {
    if (id in old) continue;
    const [x, start] = asList(at) as [number, number];
    let y = start;
    while (taken.some(([a, b]) => Math.abs(a - x) < 110 && Math.abs(b - y) < 60)) y += 30;
    taken.push([x, y]);
    places.set(id, { x, y });
  }
  return moveNodes(next, places);
}

/** Sets or, with `undefined`, removes one field of a rule. */
export function setRuleField(definition: Definition, rule: string, field: string, value: unknown): Definition {
  const rules = asRecord(definition.rules);
  const { [field]: _old, ...rest } = asRecord(rules[rule]);
  const next = value === undefined ? rest : { ...asRecord(rules[rule]), [field]: value };
  return dropStalePositions({ ...definition, rules: { ...rules, [rule]: next } }, definition);
}

export { renameRuleEverywhere as renameRule };

/** Removes a rule and what only names its state. Equations keep the name, for the check to report. */
export function removeRule(definition: Definition, rule: string): Definition {
  const { [rule]: _gone, ...rules } = asRecord(definition.rules);
  const { rules: _old, ...rest } = definition;
  const next = Object.keys(rules).length > 0 ? { ...rest, rules } : rest;
  const present = ruleVariables(next);
  return removeNames(next, new Set([...[...ruleVariables(definition)].filter((id) => !present.has(id)), `${rule}.active`]));
}

const ruleVariables = (definition: Definition) =>
  new Set([...readRules(definition).map((rule) => activeName(rule.id)), ...[...ruleTargets(definition).keys()].map(inForceName)]);

/** A position may not name what a rule no longer computes. */
function dropStalePositions(next: Definition, before: Definition): Definition {
  const present = ruleVariables(next);
  const stale = [...ruleVariables(before)].filter((id) => !present.has(id));
  const layout = asRecord(next.layout);
  if (!stale.some((id) => id in layout)) return next;
  return { ...next, layout: Object.fromEntries(Object.entries(layout).filter(([id]) => !stale.includes(id))) };
}

export function removeVariables(definition: Definition, ids: readonly string[]): Definition {
  return dropStalePositions(ids.reduce(removeEverywhere, definition), definition);
}

/** Writes positions of nodes; a part moves all of its members. */
export function moveNodes(definition: Definition, places: ReadonlyMap<string, Point>): Definition {
  const layout = { ...asRecord(definition.layout) };
  const groups = new Map(readGroups(definition).map((group) => [group.id, group]));
  for (const [id, place] of places) {
    const group = groups.get(id);
    if (!group) {
      layout[id] = rounded(place);
      continue;
    }
    const before = groupCentre(group, layout);
    const placed = group.members.filter((member) => member in layout);
    if (before && placed.length === group.members.length) {
      for (const member of placed) {
        const [x, y] = asList(layout[member]) as [number, number];
        layout[member] = rounded({ x: x + place.x - before.x, y: y + place.y - before.y });
      }
    } else {
      for (const [member, point] of blockAround(group.members, place)) layout[member] = rounded(point);
    }
  }
  return { ...definition, layout };
}

/**
 * Gives every node without a position the place where the diagram shows it now. With `shown`, the graph
 * of the read-only diagram, nothing jumps when editing starts.
 */
export function fixPositions(definition: Definition, shown?: Graph): Definition {
  if (shown) {
    const layout = asRecord(definition.layout);
    const seen = layoutGraph(shown, readGroups(definition)).nodes.filter((node) => node.kind !== "cloud" && !(node.id in layout));
    return fixPositions(moveNodes(definition, new Map(seen.map((node) => [node.id, node]))));
  }
  const graph = structureOf(definition);
  const open = new Set(graph.nodes.filter((node) => node.x === null).map((node) => node.id));
  if (open.size === 0) return definition;
  const places = layoutGraph(graph).nodes.filter((node) => open.has(node.id));
  return moveNodes(definition, new Map(places.map((node) => [node.id, node])));
}

/** Lays the whole diagram out again. */
export function arrange(definition: Definition): Definition {
  return fixPositions({ ...definition, layout: {} });
}

/**
 * The document to save. While nothing was moved, positions that only the editor needed stay out,
 * so that a changed equation does not add a layout to a model that never had one.
 */
export function toSave(edited: Definition, original: Definition, moved: boolean): Definition {
  if (moved || Object.keys(asRecord(original.layout)).length > 0) return edited;
  const { layout: _layout, ...rest } = edited;
  return "layout" in original ? { ...rest, layout: original.layout } : rest;
}

/** Links that were drawn but are not used in an equation yet, still valid in this document. */
export function openLinks(definition: Definition, links: readonly Link[]): Link[] {
  return links.filter(
    ({ source, target }) => findItem(definition, source) && findItem(definition, target) && !reads(definition, target, source),
  );
}
