/**
 * A small engine, so that the mock answers for any model that is edited in the browser. It covers
 * stocks, flows, auxiliaries, constants, tables, arrays, modules and rules. Agents and
 * processes only return stand-in numbers. Results are for looking at pages, not for conclusions.
 */

import { timeOf } from "./dates.mjs";

const TOKEN = /\s*(?:((?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)|([A-Za-z_]\w*)|(\*\*|<=|>=|==|!=|[-+*/%()<>,.:[\]]))/y;
const LEVELS = [["or"], ["and"], ["<", "<=", ">", ">=", "==", "!="], ["+", "-"], ["*", "/", "%"]];

/** Expression text to a tree of [operator, ...operands]. */
export function parse(source) {
  const text = String(source);
  const tokens = [];
  TOKEN.lastIndex = 0;
  while (TOKEN.lastIndex < text.trimEnd().length) {
    const from = TOKEN.lastIndex;
    const match = TOKEN.exec(text);
    if (!match) throw new Error(`cannot parse '${text}': invalid syntax at '${text.slice(from).trim()[0]}'`);
    tokens.push(match[1] !== undefined ? ["number", Number(match[1])] : match[2] ? ["name", match[2]] : ["op", match[3]]);
  }
  let at = 0;
  const peek = () => tokens[at]?.[1];
  const take = (value) => (peek() === value ? ((at += 1), true) : false);
  const need = (value) => {
    if (!take(value)) throw new Error(`cannot parse '${text}': expected '${value}'`);
  };
  const choice = () => {
    const value = binary(0);
    if (!take("if")) return value;
    const test = binary(0);
    need("else");
    return ["if", test, value, choice()];
  };
  const binary = (level) => {
    if (level === LEVELS.length) return unary();
    let left = binary(level + 1);
    while (tokens[at] && tokens[at][0] !== "number" && LEVELS[level].includes(peek())) {
      const operator = tokens[(at += 1) - 1][1];
      left = [operator, left, binary(level + 1)];
    }
    return left;
  };
  const unary = () => {
    if (take("-")) return ["neg", unary()];
    if (take("+")) return unary();
    if (take("not")) return ["not", unary()];
    const base = atom();
    return take("**") ? ["**", base, unary()] : base;
  };
  const atom = () => {
    const token = tokens[(at += 1) - 1];
    if (!token) throw new Error(`cannot parse '${text}': the equation is incomplete`);
    if (token[0] === "number") return ["number", token[1]];
    if (token[1] === "(") {
      const inner = choice();
      need(")");
      return inner;
    }
    if (token[0] !== "name") throw new Error(`cannot parse '${text}': unexpected '${token[1]}'`);
    let name = token[1];
    if (take(".")) name += `_${tokens[(at += 1) - 1]?.[1]}`;
    if (take("(")) {
      const parts = [];
      while (!take(")")) {
        parts.push(choice());
        if (peek() !== ")") need(",");
      }
      return ["call", name, ...parts];
    }
    if (take("[")) {
      const index = [];
      do index.push(tokens[(at += 1) - 1]?.[1]); while (take(","));
      need("]");
      return ["name", name, index.join(",")];
    }
    return ["name", name];
  };
  const tree = choice();
  if (at < tokens.length) throw new Error(`cannot parse '${text}': unexpected '${peek()}'`);
  return tree;
}

const FUNCTIONS = {
  abs: Math.abs, sqrt: Math.sqrt, exp: Math.exp, ln: Math.log, log10: Math.log10, sin: Math.sin, cos: Math.cos, tan: Math.tan,
  floor: Math.floor, integer: Math.trunc, min: Math.min, max: Math.max, mod: (a, b) => a % b,
  zidz: (a, b) => (b ? a / b : 0), xidz: (a, b, x) => (b ? a / b : x), if_then_else: (test, a, b) => (test ? a : b),
  // Stand-ins: without memory, a delay passes its input on.
  smooth: (x) => x, smooth_i: (x) => x, delay1: (x) => x, delay3: (x) => x, initial: (x) => x, latch: (on) => on, random_uniform: (a, b) => (a + b) / 2,
};
const TIMED = { step: (t, height, at) => (t > at ? height : 0), ramp: (t, slope, a, b) => slope * Math.max(0, Math.min(t, b) - a), pulse: (t, a, width) => (t > a && t < a + width ? 1 : 0) };
const BUILT_IN = new Set(["time", "time_step", "initial_time", "final_time", "pi"]);
const OPERATORS = {
  "+": (a, b) => a + b, "-": (a, b) => a - b, "*": (a, b) => a * b, "/": (a, b) => a / b, "%": (a, b) => a % b, "**": (a, b) => a ** b,
  "<": (a, b) => +(a < b), "<=": (a, b) => +(a <= b), ">": (a, b) => +(a > b), ">=": (a, b) => +(a >= b), "==": (a, b) => +(a === b), "!=": (a, b) => +(a !== b),
  and: (a, b) => +(!!a && !!b), or: (a, b) => +(!!a || !!b), neg: (a) => -a, not: (a) => +!a,
};

export function namesIn(tree) {
  if (tree[0] === "number") return [];
  if (tree[0] === "name") return BUILT_IN.has(tree[1]) ? [] : [tree[1]];
  if (tree[0] === "call") return [...(isFunction(tree[1]) ? [] : [tree[1]]), ...tree.slice(2).flatMap(namesIn)];
  return tree.slice(1).flatMap(namesIn);
}
const isFunction = (name) => name in FUNCTIONS || name in TIMED || name === "sum";

const interpolate = (points, x) => {
  if (x <= points[0][0]) return points[0][1];
  const next = points.findIndex(([px]) => px >= x);
  if (next === -1) return points.at(-1)[1];
  const [[x0, y0], [x1, y1]] = [points[next - 1], points[next]];
  return y0 + ((y1 - y0) * (x - x0)) / (x1 - x0 || 1);
};

const items = (section) => Object.entries(section ?? {});
const isObject = (value) => typeof value === "object" && value !== null && !Array.isArray(value);
const long = (value, key) => (isObject(value) ? value : { [key]: value });

/** Modules become ordinary variables named `module_variable`. */
function flatten(definition) {
  const flat = Object.fromEntries(
    ["constants", "stocks", "flows", "auxiliaries", "lookups"].map((name) => [name, { ...definition[name] }]),
  );
  for (const [id, module] of items(definition.modules)) {
    const template = definition.templates?.[module.use];
    if (!template) throw Object.assign(new Error(`unknown template '${module.use}'`), { path: `modules.${id}` });
    const local = new Set([...(template.inputs ?? []), ...Object.keys(flat).flatMap((name) => Object.keys(template[name] ?? {}))]);
    const rename = (text) => String(text).replace(/[A-Za-z_]\w*/g, (word) => (local.has(word) ? `${id}_${word}` : word));
    for (const [name, value] of items(template.constants)) flat.constants[`${id}_${name}`] = module.set?.[name] ?? value;
    for (const [name, value] of items(template.stocks)) {
      const names = (list) => (list ?? []).map((flow) => `${id}_${flow}`);
      flat.stocks[`${id}_${name}`] = { ...value, initial: rename(value.initial ?? 0), inflows: names(value.inflows), outflows: names(value.outflows) };
    }
    for (const section of ["flows", "auxiliaries"]) {
      for (const [name, value] of items(template[section])) flat[section][`${id}_${name}`] = rename(long(value, "equation").equation);
    }
    for (const [name, value] of items(module.inputs)) flat.auxiliaries[`${id}_${name}`] = value;
  }
  return withRules(definition, flat);
}

/** Rules become `<rule>_active` and `<constant>_in_force`, which every equation then reads. */
function withRules(definition, flat) {
  const rules = items(definition.rules);
  if (rules.length === 0) return flat;
  const targets = new Set();
  for (const [name, rule] of rules) {
    for (const [target] of items(rule.set)) {
      const constant = flat.constants[target];
      if (constant === undefined || constant.dims) throw Object.assign(new Error(`'${target}' is not a constant without dimensions`), { path: `rules.${name}.set` });
      targets.add(target);
    }
    if (items(rule.set).length === 0) throw Object.assign(new Error("a rule must set at least one constant"), { path: `rules.${name}.set` });
  }
  const inForce = (text, own) => String(text).replace(/[A-Za-z_]\w*/g, (word) => (targets.has(word) && word !== own ? `${word}_in_force` : word));
  for (const section of ["flows", "auxiliaries"]) {
    for (const [id, value] of items(flat[section])) flat[section][id] = { ...long(value, "equation"), equation: inForce(long(value, "equation").equation) };
  }
  for (const [id, value] of items(flat.stocks)) if (value.net_flow !== undefined) flat.stocks[id] = { ...value, net_flow: inForce(value.net_flow) };
  for (const [name, { when, until, at_least = 0, label, doc }] of rules) {
    const on = inForce(when ?? "");
    flat.auxiliaries[`${name}_active`] = { equation: `latch(${on}, ${until === undefined ? `not (${on})` : inForce(until)}, ${inForce(at_least)})`, label: `${label || name.replaceAll("_", " ")}: active`, unit: "dimensionless", doc };
  }
  for (const target of targets) {
    const equation = rules.filter(([, rule]) => target in rule.set).reduce((rest, [name, rule]) => `((${inForce(rule.set[target], target)}) if ${name}_active > 0 else ${rest})`, target);
    const { label, unit, doc } = long(flat.constants[target], "value");
    flat.auxiliaries[`${target}_in_force`] = { equation, label: `${label || target.replaceAll("_", " ")} in force`, unit, doc };
  }
  return flat;
}

/** Outputs of agents and processes, as smooth curves that depend on nothing. */
function standIns(definition) {
  const found = {};
  for (const [id, agent] of items(definition.agents)) {
    const total = Number(agent.count) || 100;
    found[`${id}_count`] = ["agent", "count", () => total];
    (agent.states ?? []).forEach((state, index) => {
      found[`${id}_${state}`] = ["agent", state, (t) => Math.round(index === 0 ? total * (0.7 + 0.3 * Math.exp(-t / 8)) : (total * 0.3 * (1 - Math.exp(-t / 8))) / (agent.states.length - 1))];
    });
    for (const name of Object.keys(agent.attributes ?? {})) {
      found[`${id}_mean_${name}`] = ["agent", `mean ${name}`, () => 40];
      found[`${id}_total_${name}`] = ["agent", `total ${name}`, () => 40 * total];
    }
    for (const step of agent.transitions ?? []) found[`${id}_${step.from}_to_${step.to}`] = ["agent", `${step.from} to ${step.to}`, (t) => 20 + 10 * Math.exp(-t / 8)];
  }
  for (const [id, process] of items(definition.processes)) {
    found[`${id}_arrived`] = ["process", "arrived", (t) => Math.floor(12 * t)];
    found[`${id}_completed`] = ["process", "completed", (t) => Math.max(0, Math.floor(12 * t) - 3)];
    found[`${id}_abandoned`] = ["process", "abandoned", () => 0];
    found[`${id}_in_system`] = ["process", "in system", (t) => 3 + Math.round(2 * Math.sin(t))];
    found[`${id}_mean_duration`] = ["process", "mean duration", () => 0.25];
    for (const { name } of process.stages ?? []) {
      found[`${id}_${name}_queue`] = ["process", `${name} queue`, (t) => Math.max(0, Math.round(2 * Math.sin(t)))];
      found[`${id}_${name}_busy`] = ["process", `${name} in service`, () => 3];
      found[`${id}_${name}_wait`] = ["process", `${name} mean wait`, () => 0.05];
    }
    for (const name of Object.keys(process.resources ?? {})) found[`${id}_${name}_use`] = ["process", `${name} use`, () => 0.8];
  }
  return found;
}

/** Checks a document and prepares it for `simulate`. Throws `{issues}` when it is not valid. */
export function compile(definition) {
  const issues = [];
  const fail = (path, message) => issues.push({ path, message });
  let flat;
  try {
    flat = flatten(definition);
  } catch (error) {
    throw Object.assign(error, { issues: [{ path: error.path ?? "", message: error.message }] });
  }
  const extra = standIns(definition);
  const elements = (dims) => (dims?.length ? dims.map((dim) => definition.dimensions?.[dim] ?? []).reduce((left, right) => left.flatMap((a) => right.map((b) => `${a},${b}`))) : [null]);
  const boundOf = (dims, element) => dims && Object.fromEntries(dims.map((dim, index) => [dim, element.split(",")[index]]));
  const flat_id = (id, element) => (element === null ? id : `${id}[${element}]`);
  const nodes = new Map();
  const kinds = new Map();
  const add = (id, kind, raw, key) => {
    const item = long(raw, key);
    kinds.set(id, { kind, item });
    return item;
  };
  const tree = (text, path) => {
    try {
      if (text === undefined || text === null || String(text).trim() === "") throw new Error("the equation is empty");
      return parse(text);
    } catch (error) {
      fail(path, error.message);
      return ["number", 0];
    }
  };
  for (const [id, raw] of items(flat.constants)) {
    const item = add(id, "constant", raw, "value");
    if (!item.dims && typeof item.value !== "number") fail(`constants.${id}`, "value must be a number");
    elements(item.dims).forEach((element, index) => {
      const value = element === null || typeof item.value === "number" ? item.value : (item.value?.[element] ?? item.value?.[index]);
      nodes.set(flat_id(id, element), { kind: "constant", value: Number(value) || 0 });
    });
  }
  for (const [section, kind] of [["flows", "flow"], ["auxiliaries", "auxiliary"]]) {
    for (const [id, raw] of items(flat[section])) {
      const item = add(id, kind, raw, "equation");
      const equation = tree(item.equation, `${section}.${id}`);
      for (const element of elements(item.dims)) nodes.set(flat_id(id, element), { kind, equation, bound: boundOf(item.dims, element) });
    }
  }
  for (const [id, raw] of items(flat.stocks)) {
    const item = add(id, "stock", raw, "initial");
    const initial = tree(item.initial ?? 0, `stocks.${id}`);
    const net = item.net_flow === undefined ? null : tree(item.net_flow, `stocks.${id}`);
    for (const flow of [...(item.inflows ?? []), ...(item.outflows ?? [])]) {
      if (!(flow in flat.flows)) fail(`stocks.${id}`, `unknown flow '${flow}'`);
    }
    for (const element of elements(item.dims)) {
      const name = (flow) => flat_id(flow, element);
      nodes.set(flat_id(id, element), {
        kind: "stock", initial, net, bound: boundOf(item.dims, element),
        inflows: (item.inflows ?? []).map(name), outflows: (item.outflows ?? []).map(name),
      });
    }
  }
  const tables = {};
  for (const [id, raw] of items(flat.lookups)) tables[id] = add(id, "lookup", raw, "points").points;
  for (const [id, raw] of items(definition.data)) {
    add(id, "data", raw, "values");
    nodes.set(id, { kind: "data", points: raw.times.map((time, index) => [timeOf(time, definition.time ?? {}), raw.values[index]]) });
  }
  for (const [id, [kind, text, value]] of Object.entries(extra)) {
    kinds.set(id, { kind, item: { label: `${id.slice(0, id.indexOf("_"))}: ${text}` } });
    nodes.set(id, { kind, value });
  }

  for (const [id, { kind, item }] of kinds) {
    const section = { flow: "flows", auxiliary: "auxiliaries", stock: "stocks" }[kind];
    if (!section) continue;
    for (const text of [item.equation, item.initial, item.net_flow]) {
      if (text === undefined) continue;
      let used = [];
      try {
        used = namesIn(parse(text));
      } catch {
        continue; // Reported above.
      }
      for (const name of new Set(used)) if (!kinds.has(name)) fail(`${section}.${id}`, `unknown name '${name}'`);
    }
  }
  const constant = (path, set) => {
    for (const name of Object.keys(set ?? {})) if (nodes.get(name)?.kind !== "constant") fail(path, `'${name}' is not a constant`);
  };
  for (const [name, scenario] of items(definition.scenarios)) constant(`scenarios.${name}`, scenario.set);
  for (const section of ["sensitivity", "optimization", "calibration", "policies"]) {
    for (const [name, spec] of items(definition[section])) constant(`${section}.${name}`, spec.parameters);
  }
  for (const name of Object.keys(definition.layout ?? {})) if (!kinds.has(name)) fail(`layout.${name}`, `unknown variable '${name}'`);
  const time = { start: 0, stop: 100, step: 1, unit: "", ...definition.time };
  if (!(time.stop > time.start)) fail("time", "stop must be greater than start");
  if (nodes.size === 0) fail("", "the model has no variables");

  const model = { definition, nodes, kinds, tables, time };
  if (issues.length === 0) findCycles(model, fail);
  if (issues.length > 0) throw Object.assign(new Error("The model is not valid"), { issues });
  return model;
}

function findCycles(model, fail) {
  const state = new Map();
  const visit = (id) => {
    if (state.get(id) === "done" || model.kinds.get(id)?.kind === "stock") return;
    if (state.get(id) === "open") return fail(`auxiliaries.${id}`, `'${id}' depends on itself without a stock in between`);
    state.set(id, "open");
    const { item } = model.kinds.get(id);
    // The state of a rule comes from the step before.
    if (item.equation !== undefined && !String(item.equation).startsWith("latch(")) for (const name of namesIn(parse(item.equation))) visit(name);
    state.set(id, "done");
  };
  for (const id of model.kinds.keys()) visit(id);
}

function evaluate(tree, scope) {
  const [head, ...rest] = tree;
  if (head === "number") return rest[0];
  if (head === "name") return scope.read(rest[0], rest[1]);
  if (head === "if") return evaluate(evaluate(rest[0], scope) ? rest[1] : rest[2], scope);
  if (head === "call") {
    const [name, ...parts] = rest;
    if (name === "sum") return scope.all(parts[0][1], parts[0][2]).reduce((total, value) => total + value, 0);
    const values = parts.map((part) => evaluate(part, scope));
    if (name in scope.tables) return interpolate(scope.tables[name], values[0]);
    return name in TIMED ? TIMED[name](scope.time, ...values) : FUNCTIONS[name](...values);
  }
  return OPERATORS[head](...rest.map((part) => evaluate(part, scope)));
}

/** All values at one moment, computed on demand from the stocks. */
function moment(model, state, constants, time, forced = {}) {
  const values = { ...forced };
  const built = { time, time_step: model.time.step, initial_time: model.time.start, final_time: model.time.stop, pi: Math.PI };
  const scope = (bound) => ({
    time,
    tables: model.tables,
    read: (name, index) => (index === undefined || !model.kinds.has(name) ? value(name) : value(`${name}[${index.split(",").map((part) => bound?.[part] ?? part).join(",")}]`)),
    all: (name, index = ":") => {
      const wanted = index.split(",").map((part) => (part === ":" ? null : (bound?.[part] ?? part)));
      const fits = (id) => id.slice(name.length + 1, -1).split(",").every((part, at) => (wanted[at] ?? part) === part);
      return [...model.nodes.keys()].filter((id) => id === name || (id.startsWith(`${name}[`) && fits(id))).map(value);
    },
  });
  const value = (id) => {
    if (id in values) return values[id];
    if (id in built) return built[id];
    const node = model.nodes.get(id);
    if (!node) throw new Error(`unknown name '${id}'`);
    if (node.kind === "stock") values[id] = state[id] ?? evaluate(node.initial, scope(node.bound));
    else if (node.kind === "constant") values[id] = typeof constants[id] === "function" ? constants[id](time) : (constants[id] ?? node.value);
    else if (node.kind === "data") values[id] = interpolate(node.points, time);
    else values[id] = node.equation ? evaluate(node.equation, scope(node.bound)) : node.value(time);
    return values[id];
  };
  const net = (id) => {
    const node = model.nodes.get(id);
    if (node.net) return evaluate(node.net, scope(node.bound));
    const total = (names) => names.reduce((sum, name) => sum + value(name), 0);
    return total(node.inflows) - total(node.outflows);
  };
  return { value, net, of: (tree) => evaluate(tree, scope()), equation: (id) => evaluate(model.nodes.get(id).equation, scope(model.nodes.get(id).bound)) };
}

const POINTS = 400;

export function simulate(model, overrides = {}, time = model.time) {
  const stocks = [...model.nodes].filter(([, node]) => node.kind === "stock").map(([id]) => id);
  const shown = [...model.nodes.keys()];
  const timed = { ...model, time: { ...model.time, ...time } };
  const { start, stop, step } = timed.time;
  const total = Math.round((stop - start) / step);
  const every = Math.max(1, Math.ceil(total / POINTS));
  const first = moment(timed, {}, overrides, start);
  const rules = [...model.nodes].flatMap(([id, node]) => (node.equation?.[1] === "latch" ? [{ id, when: node.equation[2], until: node.equation[3], least: node.equation[4], since: 0 }] : []));
  let held = Object.fromEntries(rules.map(({ id }) => [id, 0]));
  let state = Object.fromEntries(stocks.map((id) => [id, first.value(id)]));
  const times = [];
  const series = Object.fromEntries(shown.map((id) => [id, []]));
  for (let index = 0; index <= total; index += 1) {
    const t = start + index * step;
    if (index % every === 0 || index === total) {
      const now = moment(timed, state, overrides, t, held);
      times.push(t);
      for (const id of shown) series[id].push(Number.isFinite(now.value(id)) ? now.value(id) : null);
    }
    // Heun's method: accurate enough to look at.
    const slope = moment(timed, state, overrides, t + step * 1e-6, held);
    const ahead = Object.fromEntries(stocks.map((id) => [id, state[id] + step * slope.net(id)]));
    const later = moment(timed, ahead, overrides, t + step * (1 - 1e-6), held);
    // Conditions of this step decide about the next one.
    const seen = rules.length > 0 ? moment(timed, state, overrides, t, held) : null;
    held = Object.fromEntries(rules.map((rule) => {
      const on = held[rule.id] ? !(seen.of(rule.until) && t + step - rule.since >= seen.of(rule.least) - 1e-9) : !!seen.of(rule.when);
      if (on && !held[rule.id]) rule.since = t + step;
      return [rule.id, +on];
    }));
    state = Object.fromEntries(stocks.map((id) => [id, state[id] + (step / 2) * (slope.net(id) + later.net(id))]));
  }
  return { times, series };
}

const base = (id) => id.split("[")[0];

/** Change of `target` for a small change of `source` at one moment of a run. */
function partial(model, series, index, time, overrides, source, target) {
  const at = Object.fromEntries(Object.entries(series).map(([id, values]) => [id, values[index]]));
  const node = model.nodes.get(target);
  const value = at[source] ?? 0;
  const delta = Math.abs(value) * 1e-4 || 1e-4;
  const probe = (change) => {
    const { [target]: _own, ...known } = at;
    const env = moment(model, known, overrides, time, { ...known, [source]: value + change });
    return node.net ? env.net(target) : env.equation(target);
  };
  return (probe(delta) - probe(-delta)) / (2 * delta);
}

function links(model) {
  const found = new Map();
  const add = (source, target, type, polarity) => {
    const key = `${source}>${target}`;
    if (source !== target && !found.has(key)) found.set(key, { source, target, type, polarity });
  };
  for (const [id, { kind, item }] of model.kinds) {
    if (kind !== "stock") continue;
    for (const flow of item.inflows ?? []) add(flow, id, "flow", "+");
    for (const flow of item.outflows ?? []) add(id, flow, "flow", "-");
  }
  for (const [id, { item }] of model.kinds) {
    for (const text of [item.equation, item.net_flow, item.initial]) {
      if (text === undefined) continue;
      for (const source of namesIn(parse(text))) add(source, id, "influence", "?");
    }
  }
  return [...found.values()];
}

export function graphOf(model) {
  const { times, series } = simulate(model);
  const middle = Math.floor(times.length / 2);
  const element = (id) => (model.nodes.has(id) ? id : [...model.nodes.keys()].find((name) => base(name) === id));
  const edges = links(model).map((edge) => {
    if (edge.type === "flow" || !model.kinds.get(edge.target).item.equation || !element(edge.source)) return edge;
    const gain = partial(model, series, middle, times[middle], {}, element(edge.source), element(edge.target));
    return { ...edge, polarity: gain > 0 ? "+" : gain < 0 ? "-" : "?" };
  });
  const nodes = [...model.kinds].map(([id, { kind, item }]) => {
    const place = model.definition.layout?.[id];
    const flows = [...(item.inflows ?? []).map((name) => `+ ${name}`), ...(item.outflows ?? []).map((name) => `- ${name}`)].join(" ");
    const equation = kind === "stock" ? `integral of ${item.net_flow ?? (flows.replace(/^\+ /, "") || "0")}, starting at ${item.initial ?? 0}`
      : kind === "lookup" ? item.points.map((point) => `(${point.join(", ")})`).join(", ")
      : String(isObject(item.value) ? JSON.stringify(item.value) : (item.equation ?? item.value ?? ""));
    return { id, kind, label: item.label || id.replaceAll("_", " "), unit: item.unit ?? "", doc: item.doc ?? "", equation, x: place?.[0] ?? null, y: place?.[1] ?? null };
  });
  return { nodes, edges, loops: loopsIn(model, edges) };
}

/** Feedback loops up to twelve nodes, along causes: an outflow acts on its stock. */
function loopsIn(model, edges) {
  const next = new Map();
  for (const { source, target, type, polarity } of edges) {
    const [from, to] = type === "flow" && polarity === "-" ? [target, source] : [source, target];
    next.set(from, [...(next.get(from) ?? []), [to, polarity]]);
  }
  const order = [...model.kinds.keys()];
  const loops = [];
  const walk = (start, id, path, sign) => {
    for (const [to, polarity] of next.get(id) ?? []) {
      const total = sign === "?" || polarity === "?" ? "?" : sign === polarity ? "+" : "-";
      if (to === start) loops.push({ nodes: path, polarity: { "+": "R", "-": "B", "?": "?" }[total] });
      else if (path.length < 12 && !path.includes(to) && order.indexOf(to) > order.indexOf(start)) walk(start, to, [...path, to], total);
    }
  };
  for (const id of order) walk(id, id, [id], "+");
  return loops.sort((a, b) => a.nodes.length - b.nodes.length);
}

/** Share of every loop in the sum of all loop gains, sampled along the run. */
export function loopScores(model, overrides) {
  const { times, series } = simulate(model, overrides);
  const { edges, loops } = graphOf(model);
  const kindOf = (id) => model.kinds.get(id).kind;
  const element = (id) => (model.nodes.has(id) ? id : [...model.nodes.keys()].find((name) => base(name) === id));
  const gain = (source, target, index) => {
    if (kindOf(target) === "stock") return edges.some((edge) => edge.source === source && edge.target === target) ? 1 : -1;
    return partial(model, series, index, times[index], overrides, element(source), element(target));
  };
  const scores = loops.map(() => []);
  times.forEach((_, index) => {
    const gains = loops.map(({ nodes }) => nodes.reduce((total, id, at) => total * gain(id, nodes[(at + 1) % nodes.length], index), 1));
    const sum = gains.reduce((total, value) => total + Math.abs(value) ** (1 / 2), 0) || 1;
    gains.forEach((value, at) => scores[at].push((Math.sign(value) * Math.abs(value) ** (1 / 2)) / sum));
  });
  const share = (values) => values.reduce((total, value) => total + Math.abs(value), 0) / values.length;
  return {
    time: { unit: model.time.unit, values: times }, complete: true,
    loops: loops.map((loop, index) => ({ id: `loop-${index + 1}`, ...loop, scores: scores[index], share: share(scores[index]) })).sort((a, b) => b.share - a.share),
  };
}

/** Why a variable changed: flows add up for a stock; other inputs are changed one at a time. */
export function causesOf(model, overrides, variable, from, to) {
  const { times, series } = simulate(model, overrides);
  const nearest = (time) => times.reduce((best, value, index) => (Math.abs(value - time) < Math.abs(times[best] - time) ? index : best), 0);
  const [a, b] = [nearest(from), nearest(to)];
  const node = model.nodes.get(variable);
  const label = (id) => model.kinds.get(base(id)).item.label || id.replaceAll("_", " ");
  const entry = (id, contribution) => ({ id, label: label(id), before: series[id][a], after: series[id][b], contribution });
  const change = series[variable][b] - series[variable][a];
  let causes = [];
  if (node.kind === "stock" && !node.net) {
    const integral = (id) => times.slice(a, b).reduce((sum, time, at) => sum + ((series[id][a + at] + series[id][a + at + 1]) / 2) * (times[a + at + 1] - time), 0);
    causes = [...node.inflows.map((id) => entry(id, integral(id))), ...node.outflows.map((id) => entry(id, -integral(id)))];
  } else if (node.equation) {
    const at = (index) => Object.fromEntries(Object.entries(series).filter(([id]) => id !== variable).map(([id, values]) => [id, values[index]]));
    const inputs = [...new Set(namesIn(node.equation))].flatMap((name) => [...model.nodes.keys()].filter((id) => base(id) === name));
    const start = moment(model, {}, overrides, times[a], at(a)).equation(variable);
    causes = inputs.map((id) => entry(id, moment(model, {}, overrides, times[a], { ...at(a), [id]: series[id][b] }).equation(variable) - start));
  }
  return {
    variable, from: times[a], to: times[b], before: series[variable][a], after: series[variable][b],
    causes: causes.sort((x, y) => Math.abs(y.contribution) - Math.abs(x.contribution)),
    other: change - causes.reduce((sum, cause) => sum + cause.contribution, 0),
  };
}

const GREEK_FREE = (name) => `\\mathrm{${name.replaceAll("_", "\\_")}}`;
const PRECEDENCE = { or: 1, and: 2, "<": 3, "<=": 3, ">": 3, ">=": 3, "==": 3, "!=": 3, "+": 4, "-": 4, "*": 5, "%": 5 };

export function toLatex(tree, outer = 0) {
  const [head, ...rest] = tree;
  if (head === "number") return String(rest[0]);
  if (head === "name") return GREEK_FREE(rest[0]) + (rest[1] ? `_{\\mathrm{${rest[1]}}}` : "");
  if (head === "/") return `\\frac{${toLatex(rest[0])}}{${toLatex(rest[1])}}`;
  if (head === "**") return `{${toLatex(rest[0], 9)}}^{${toLatex(rest[1])}}`;
  if (head === "neg") return `-${toLatex(rest[0], 6)}`;
  if (head === "call") return `${GREEK_FREE(rest[0])}\\left(${rest.slice(1).map((part) => toLatex(part)).join(", ")}\\right)`;
  if (head === "if") return `\\begin{cases}${toLatex(rest[1])} & \\text{if } ${toLatex(rest[0])}\\\\ ${toLatex(rest[2])} & \\text{otherwise}\\end{cases}`;
  const level = PRECEDENCE[head] ?? 6;
  const sign = { "*": "\\,", "<=": "\\le", ">=": "\\ge", "!=": "\\ne", "==": "=", "%": "\\bmod", and: "\\land", or: "\\lor", not: "\\lnot" }[head] ?? head;
  const text = rest.length === 1 ? `${sign} ${toLatex(rest[0], 6)}` : `${toLatex(rest[0], level)} ${sign} ${toLatex(rest[1], level + 1)}`;
  return level < outer ? `\\left(${text}\\right)` : text;
}

export function equationsOf(model) {
  return graphOf(model).nodes.map(({ id, label, kind, unit, doc, equation }) => {
    const { item } = model.kinds.get(id);
    const own = GREEK_FREE(id);
    let latex = `${own} = \\text{${kind}}`;
    if (item.equation !== undefined) latex = `${own} = ${toLatex(parse(item.equation))}`;
    if (kind === "constant" && typeof item.value === "number") latex = `${own} = ${item.value}`;
    if (kind === "stock") {
      const net = item.net_flow ?? ([...(item.inflows ?? []), ...(item.outflows ?? []).map((name) => `-${name}`)].join("+").replaceAll("+-", "-") || "0");
      latex = `\\frac{d}{dt} ${own} = ${toLatex(parse(net))},\\quad ${own}(0) = ${toLatex(parse(item.initial ?? 0))}`;
    }
    return { id, label, kind, unit, doc, text: equation, latex };
  });
}
