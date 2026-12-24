import type { Dataset, Definition, ResultBase, Series, ValidationIssue } from "./api";
import { nameUses, renameInExpression } from "./expression";
import { formatNumber } from "./format";
import { humanize } from "./names";
import { asRecord, asText } from "./references";

/**
 * Rules of a model: while one is active, some constants have other values. The engine writes a rule as
 * ordinary variables, `<rule>_active` and `<constant>_in_force`; this module knows both sides.
 */

export type Rule = {
  id: string;
  label: string;
  doc: string;
  when: string;
  until: string | null;
  atLeast: string | null;
  set: { constant: string; value: string }[];
};

export const activeName = (rule: string) => `${rule}_active`;
export const inForceName = (constant: string) => `${constant}_in_force`;

export function readRules(definition: Definition): Rule[] {
  return Object.entries(asRecord(definition.rules)).map(([id, raw]) => {
    const fields = asRecord(raw);
    return {
      id,
      label: asText(fields.label) || humanize(id),
      doc: asText(fields.doc),
      when: asText(fields.when),
      until: asText(fields.until) || null,
      atLeast: asText(fields.at_least) || null,
      set: Object.entries(asRecord(fields.set)).map(([constant, value]) => ({ constant, value: asText(value) })),
    };
  });
}

/** Constants that rules set, each with the names of these rules in the order of the file. */
export function ruleTargets(definition: Definition): Map<string, string[]> {
  const targets = new Map<string, string[]>();
  for (const rule of readRules(definition)) {
    for (const { constant } of rule.set) targets.set(constant, [...(targets.get(constant) ?? []), rule.id]);
  }
  return targets;
}

/** A variable that the engine derives from rules. */
export type Computed = {
  id: string;
  label: string;
  unit: string;
  doc: string;
  equation: string;
  rules: string[];
  /** The constant whose value in force this is; null for the state of a rule. */
  constant: string | null;
  /** Expressions with the names that they read, before values in force are put in. */
  reads: { text: string; own: string | null }[];
};

/** Puts values in force where an equation names a constant that a rule sets. */
export function withValuesInForce(text: string, targets: ReadonlyMap<string, unknown>, own: string | null = null): string {
  let result = text;
  for (const target of targets.keys()) {
    if (target !== own) result = renameInExpression(result, target, inForceName(target));
  }
  return result;
}

/** The variables of all rules, with the equations that the engine gives them. */
export function computedVariables(definition: Definition): Computed[] {
  const rules = readRules(definition);
  const targets = ruleTargets(definition);
  const inForce = (text: string, own: string | null = null) => withValuesInForce(text, targets, own);
  const states = rules.map<Computed>((rule) => {
    const when = inForce(rule.when);
    const until = rule.until === null ? `not (${when})` : inForce(rule.until);
    return {
      id: activeName(rule.id),
      label: `${rule.label}: active`,
      unit: "dimensionless",
      doc: rule.doc,
      equation: `latch(${when}, ${until}, ${inForce(rule.atLeast ?? "0")})`,
      rules: [rule.id],
      constant: null,
      reads: [rule.when, rule.until, rule.atLeast].flatMap((text) => (text === null ? [] : [{ text, own: null }])),
    };
  });
  const values = [...targets].map<Computed>(([constant, owners]) => {
    const raw = asRecord(definition.constants)[constant];
    const fields = asRecord(raw);
    const reads: Computed["reads"] = [{ text: constant, own: constant }];
    let equation = constant;
    for (const owner of owners) {
      const value = rules.find((rule) => rule.id === owner)!.set.find((item) => item.constant === constant)!.value;
      equation = `((${inForce(value, constant)}) if ${activeName(owner)} > 0 else ${equation})`;
      reads.push({ text: value, own: constant }, { text: activeName(owner), own: null });
    }
    return {
      id: inForceName(constant),
      label: `${asText(fields.label) || humanize(constant)} in force`,
      unit: asText(fields.unit),
      doc: asText(fields.doc),
      equation,
      rules: owners,
      constant,
      reads,
    };
  });
  return [...states, ...values];
}

const COMPARISONS: [RegExp, string][] = [
  [/\s*>=\s*/g, " is at least "],
  [/\s*<=\s*/g, " is at most "],
  [/\s*==\s*/g, " equals "],
  [/\s*!=\s*/g, " differs from "],
  [/\s*>\s*/g, " is above "],
  [/\s*<\s*/g, " is below "],
];

/** `infected > trigger` as "infected people is above trigger (500)". Arithmetic stays as it is written. */
export function conditionInWords(expression: string, definition: Definition): string {
  let result = "";
  let done = 0;
  for (const use of nameUses(expression)) {
    result += expression.slice(done, use.start) + nameInWords(use.name, use.called, definition);
    done = use.end;
  }
  result += expression.slice(done);
  for (const [sign, words] of COMPARISONS) result = result.replace(sign, words);
  return result.replace(/\s+/g, " ").trim();
}

function nameInWords(name: string, called: boolean, definition: Definition): string {
  if (called) return name;
  for (const section of ["constants", "stocks", "flows", "auxiliaries", "data"]) {
    const items = asRecord(definition[section]);
    if (!Object.hasOwn(items, name)) continue;
    const label = asText(asRecord(items[name]).label) || humanize(name);
    const value = section === "constants" ? constantValue(definition, name) : null;
    return value === null ? label : `${label} (${formatNumber(value)})`;
  }
  return humanize(name);
}

/** Value of a constant without dimensions, else null. */
export function constantValue(definition: Definition, name: string): number | null {
  const raw = asRecord(definition.constants)[name];
  const value = typeof raw === "number" ? raw : asRecord(raw).value;
  return typeof value === "number" ? value : null;
}

/** Sentences that say what a rule does. */
export function ruleInWords(rule: Rule, definition: Definition): { when: string; until: string; set: string[] } {
  const unit = asText(asRecord(definition.time).unit);
  const words = (text: string) => conditionInWords(text, definition);
  const least = rule.atLeast === null || Number(rule.atLeast) === 0 ? "" : `, after at least ${words(rule.atLeast)}${unit ? ` ${unit}` : ""}`;
  return {
    when: `Starts when ${words(rule.when)}`,
    until: `${rule.until === null ? "Ends when that no longer holds" : `Ends when ${words(rule.until)}`}${least}`,
    set: rule.set.map(({ constant, value }) => {
      const normal = constantValue(definition, constant);
      const label = asText(asRecord(asRecord(definition.constants)[constant]).label) || humanize(constant);
      const number = Number(value);
      const shown = value.trim() !== "" && Number.isFinite(number) ? formatNumber(number) : words(value);
      return `${label} is ${shown}${normal === null ? "" : ` instead of ${formatNumber(normal)}`}`;
    }),
  };
}

/** Problems of one rule. The check of the model may name the variables that the rule becomes. */
export function ruleIssues(issues: readonly ValidationIssue[], rule: Rule): ValidationIssue[] {
  const own = `rules.${rule.id}`;
  const derived = new Set([activeName(rule.id), ...rule.set.map(({ constant }) => inForceName(constant))]);
  return issues.filter(({ path }) => {
    if (path === own || path.startsWith(`${own}.`) || path.startsWith(`${own}[`)) return true;
    const [section, id = ""] = path.split(".");
    return section === "auxiliaries" && derived.has(id);
  });
}

export type Period = { from: number; to: number };
/** A time in which something holds, drawn as a shaded part of a time chart. */
export type Span = Period & { name: string };

/** Stretches of time in which a 0/1 series is 1. The end is the first saved time at which it is 0 again. */
export function activePeriods(times: readonly number[], values: Series): Period[] {
  const periods: Period[] = [];
  let from: number | null = null;
  times.forEach((time, index) => {
    const on = (values[index] ?? 0) > 0.5;
    if (on && from === null) from = time;
    if (!on && from !== null) {
      periods.push({ from, to: time });
      from = null;
    }
  });
  if (from !== null) periods.push({ from, to: times.at(-1)! });
  return periods;
}

const ACTIVE_LABEL = /: active$/;

/** Variables that say when a rule is active. A result does not list rules, but the engine labels their states. */
export const ruleStates = (result: Pick<ResultBase, "variables">) =>
  result.variables.filter(({ id, label }) => id.endsWith("_active") && ACTIVE_LABEL.test(label));

/** When the rules of a result were active. */
export function ruleSpans(result: Pick<ResultBase, "variables" | "time">, dataset: Pick<Dataset, "series"> | undefined): Span[] {
  if (!dataset) return [];
  return ruleStates(result).flatMap(({ id, label }) => {
    const values = dataset.series[id];
    if (!values) return [];
    const name = label.replace(ACTIVE_LABEL, "");
    return activePeriods(result.time.values, values).map((period) => ({ ...period, name }));
  });
}
