import type { Variable } from "./api";

/** `pop[north]` -> `pop`; names without a subscript are returned unchanged. */
export function baseName(name: string): string {
  const bracket = name.indexOf("[");
  return bracket === -1 ? name : name.slice(0, bracket);
}

/** The subscript part, `pop[north]` -> `north`, or an empty string. */
export function elementName(name: string): string {
  const match = /\[(.*)\]$/.exec(name);
  return match?.[1] ?? "";
}

/**
 * Series that a name stands for: itself when present, every element when it is a base name,
 * and the base series when only that exists.
 */
export function matchSeries(name: string, available: readonly string[]): string[] {
  if (available.includes(name)) return [name];
  if (name.includes("[")) {
    const base = baseName(name);
    return available.includes(base) ? [base] : [];
  }
  return available.filter((key) => baseName(key) === name);
}

/** Expands a list of names without duplicates, keeping the order in which they were given. */
export function expandNames(names: readonly string[], available: readonly string[]): string[] {
  return [...new Set(names.flatMap((name) => matchSeries(name, available)))];
}

export function humanize(id: string): string {
  return id.replaceAll("_", " ");
}

export type LabelLookup = (id: string) => { label: string; unit: string };

/** Label and unit for a series id, falling back to its base variable, then to the id itself. */
export function createLabelLookup(variables: readonly Variable[]): LabelLookup {
  const byId = new Map(variables.map((variable) => [variable.id, variable]));
  return (id) => {
    const exact = byId.get(id);
    if (exact) return { label: exact.label || humanize(id), unit: exact.unit };
    const base = byId.get(baseName(id));
    const element = elementName(id);
    const label = base?.label || humanize(baseName(id));
    return { label: element ? `${label} [${element}]` : label, unit: base?.unit ?? "" };
  };
}
