/**
 * Reads names in equations without evaluating them. The rules are those of the engine
 * (packages/engine, expressions.py): names of functions and what stands in `[...]` are not variables.
 */

const FUNCTIONS =
  "abs sqrt exp ln log10 sin cos tan arcsin arccos arctan floor integer min max mod quantum zidz xidz if_then_else " +
  "step pulse pulse_train ramp smooth smooth_i smooth3 smooth3_i smooth_n delay1 delay1_i delay3 delay3_i delay_n " +
  "delay_fixed sample_if_true latch date trend forecast random_uniform random_normal random_exponential initial active_initial " +
  "sum prod vmin vmax";
const BUILT_INS = "time time_step initial_time final_time pi";
const OPERATORS = "and or not if else";
const PYTHON_WORDS =
  "False None True as assert async await break class continue def del elif except finally for from global import in " +
  "is lambda nonlocal pass raise return try while with yield";

const words = (text: string) => new Set(text.split(" "));
export const FUNCTION_NAMES = words(FUNCTIONS);
export const BUILT_IN_NAMES = words(BUILT_INS);
const OPERATOR_WORDS = words(OPERATORS);
const RESERVED = new Set([...FUNCTION_NAMES, ...BUILT_IN_NAMES, ...OPERATOR_WORDS, ...words(PYTHON_WORDS)]);

export type NameUse = {
  name: string;
  /** Second part of `upper.water`, else null. */
  member: string | null;
  /** Written as `name(...)`: a table function, because built-in functions are left out. */
  called: boolean;
  start: number;
  end: number;
};

// Numbers come first, so that the `e5` of `1e5` is not read as a name.
const TOKEN = /(\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?|[A-Za-z_][A-Za-z0-9_]*|\s+|[^]/g;

/** Every use of a variable, module or table function, in order of appearance. */
export function nameUses(expression: string): NameUse[] {
  const tokens = [...expression.matchAll(TOKEN)].filter((match) => match[0].trim() !== "");
  const uses: NameUse[] = [];
  let depth = 0;
  for (let index = 0; index < tokens.length; index += 1) {
    const token = tokens[index]!;
    const text = token[0];
    if (text === "[") depth += 1;
    else if (text === "]") depth = Math.max(0, depth - 1);
    if (depth > 0 || !/^[A-Za-z_]/.test(text) || OPERATOR_WORDS.has(text)) continue;
    const called = tokens[index + 1]?.[0] === "(";
    if (called ? FUNCTION_NAMES.has(text) : BUILT_IN_NAMES.has(text)) continue;
    const start = token.index;
    const member = tokens[index + 1]?.[0] === "." ? (tokens[index + 2]?.[0] ?? null) : null;
    if (member !== null) index += 2;
    uses.push({ name: text, member, called, start, end: start + text.length });
  }
  return uses;
}

/** Distinct names of variables, modules and table functions in an equation. */
export function namesIn(expression: string): string[] {
  return [...new Set(nameUses(expression).map((use) => use.name))];
}

/** Replaces a name where it stands for the variable; `upper.name`, `name2` and `x[name]` stay. */
export function renameInExpression(expression: string, from: string, to: string): string {
  let result = "";
  let done = 0;
  for (const use of nameUses(expression)) {
    if (use.name !== from) continue;
    result += expression.slice(done, use.start) + to;
    done = use.end;
  }
  return result + expression.slice(done);
}

/** Why a text cannot be the name of a variable, or null when it can. */
export function nameProblem(name: string, taken: ReadonlySet<string>): string | null {
  if (name === "") return "Enter a name.";
  if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(name)) {
    return "Use letters, digits and underscores, and start with a letter.";
  }
  if (RESERVED.has(name)) return `“${name}” is a word of the equation language.`;
  if (taken.has(name)) return `“${name}” already exists.`;
  return null;
}

/** Turns what a person types into a name: `Birth rate (%)` becomes `Birth_rate`. */
export function toName(text: string): string {
  const name = text
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/[^A-Za-z0-9_]+/g, "_")
    .replace(/^_+|_+$/g, "");
  return /^\d/.test(name) ? `_${name}` : name;
}

/** An equation that was never filled in. */
export function isPlaceholder(expression: string): boolean {
  return ["", "0"].includes(expression.trim());
}
