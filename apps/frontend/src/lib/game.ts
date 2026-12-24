import type { Decisions, Definition, LiveRequest, RunRequest, SourceDocument } from "./api";
import { readTime } from "./definition";
import { toName } from "./expression";
import { humanize } from "./names";
import { asList, asRecord, asText } from "./references";

/**
 * Game mode on top of `POST /models/live`: every turn simulates again from the start, with all
 * decisions so far. Earlier decisions and the noise seed do not change, so the past repeats exactly.
 */

export type Move = { time: number; values: Record<string, number> };
export type Game = {
  start: number;
  stop: number;
  /** Length of one turn, a multiple of the integration step. */
  every: number;
  now: number;
  /** Times at which the turns so far began. Their length can change during a game. */
  turns: readonly number[];
  /** Decisions in force, one entry for each time at which something changed. */
  moves: readonly Move[];
};

/** A round turn length (1, 2 or 5 times a power of ten) that gives about `turns` turns and fits the step. */
export function defaultEvery(definition: Definition, turns = 10): number {
  const { start, stop } = readTime(definition);
  const wanted = (stop - start) / turns;
  const power = 10 ** Math.floor(Math.log10(wanted));
  const [nearest] = [1, 2, 5, 10].map((lead) => lead * power).sort((a, b) => Math.abs(Math.log(a / wanted)) - Math.abs(Math.log(b / wanted)));
  return fitEvery(definition, nearest!);
}

export function fitEvery(definition: Definition, wanted: number): number {
  const { start, stop, step } = readTime(definition);
  const steps = Math.max(1, Math.round(wanted / step));
  return Math.min(stop - start, tidy(steps * step));
}

const tidy = (value: number) => Number(value.toPrecision(12));

export function startGame(definition: Definition, every: number): Game {
  const { start, stop } = readTime(definition);
  return { start, stop, every, now: start, turns: [], moves: [] };
}

/** What the model itself treats as a choice, in its policies, optimizations and scenarios; else its first constants. */
export function defaultDecisions(definition: Definition, constants: readonly string[], count = 3): string[] {
  const entries = (section: string) => Object.values((definition[section] as Record<string, Record<string, unknown>> | undefined) ?? {});
  const chosen = [
    ...entries("policies").map((policy) => policy.parameters),
    ...entries("optimization").filter((search) => search.goal !== "fit").map((search) => search.parameters),
    ...entries("scenarios").map((scenario) => scenario.set),
  ].flatMap((values) => Object.keys((values as object | undefined) ?? {}));
  const known = [...new Set(chosen)].filter((id) => constants.includes(id));
  return (known.length > 0 ? known : constants).slice(0, count);
}

/** Holds the decisions for one turn. */
export function advance(game: Game, values: Record<string, number>): Game {
  if (game.now >= game.stop) return game;
  const current = decisionsAt(game, game.now);
  const changed = Object.fromEntries(Object.entries(values).filter(([id, value]) => current[id] !== value));
  const moves = Object.keys(changed).length > 0 ? [...game.moves, { time: game.now, values: changed }] : game.moves;
  return { ...game, moves, turns: [...game.turns, game.now], now: Math.min(game.stop, tidy(game.now + game.every)) };
}

/** Takes back the last turn together with its decisions. */
export function stepBack(game: Game): Game {
  const now = game.turns.at(-1);
  if (now === undefined) return game;
  return { ...game, now, turns: game.turns.slice(0, -1), moves: game.moves.filter((move) => move.time < now) };
}

export function decisionsAt(game: Game, time: number): Record<string, number> {
  return Object.assign({}, ...game.moves.filter((move) => move.time <= time).map((move) => move.values));
}

function decisionsOf(game: Game): Decisions {
  const decisions: Decisions = {};
  for (const { time, values } of game.moves) {
    for (const [id, value] of Object.entries(values)) (decisions[id] ??= []).push([time, value]);
  }
  return decisions;
}

/** The game so far as a run that is kept, compared and explained like any other. */
export const gameRun = (modelId: string, game: Game): RunRequest => ({
  model_id: modelId,
  kind: "simulate",
  name: "Game",
  decisions: decisionsOf(game),
  time: { stop: game.now },
});

/**
 * The run up to now with every decision so far. Before the first turn there is nothing to run yet, so
 * one step is simulated, of which only the first value is shown.
 */
export function gameRequest(definition: Definition, game: Game, doc: SourceDocument): LiveRequest {
  const decisions = decisionsOf(game);
  const { step } = readTime(definition);
  return {
    source: doc.source,
    format: doc.format,
    ...(Object.keys(decisions).length > 0 ? { decisions } : {}),
    time: { stop: game.now > game.start ? game.now : tidy(game.start + step), save_step: step },
    max_points: 1000,
  };
}

/** What a dashboard shows; kept in the address of the page, so that a link carries it. */
export type Dashboard = { charts: string[]; numbers: string[]; decisions: string[]; every: number | null };

export function readDashboard(query: URLSearchParams): Partial<Dashboard> {
  const list = (key: string) => (query.has(key) ? query.get(key)!.split(";").filter(Boolean) : undefined);
  const every = Number(query.get("every"));
  return {
    charts: list("charts"),
    numbers: list("numbers"),
    decisions: list("decide"),
    ...(every > 0 && Number.isFinite(every) ? { every } : {}),
  };
}

export function writeDashboard({ charts, numbers, decisions, every }: Dashboard): string {
  const query = new URLSearchParams({ charts: charts.join(";"), numbers: numbers.join(";"), decide: decisions.join(";") });
  if (every !== null) query.set("every", String(every));
  return query.toString();
}

/** A dashboard stored in the model. */
export type SavedDashboard = Dashboard & { name: string; title: string };

/** `upper.water` in a model means the variable whose id is `upper_water`. */
const ids = (value: unknown) => asList(value).map((item) => String(item).replaceAll(".", "_"));

export function readDashboards(definition: Definition): SavedDashboard[] {
  return Object.entries(asRecord(definition.dashboards)).map(([name, raw]) => {
    const fields = asRecord(raw);
    const every = Number(fields.every ?? 0);
    return {
      name,
      title: asText(fields.title) || humanize(name),
      charts: ids(fields.charts),
      numbers: ids(fields.numbers),
      decisions: ids(fields.decisions),
      every: every > 0 ? every : null,
    };
  });
}

/** What the page shows: the address goes first, then the saved dashboard, then a choice made from the model. */
export function chooseDashboard(
  asked: Partial<Dashboard>,
  saved: Dashboard | null | undefined,
  fallback: () => Omit<Dashboard, "every">,
): Dashboard {
  const rest = saved ?? { ...fallback(), every: null };
  return {
    charts: asked.charts ?? rest.charts,
    numbers: asked.numbers ?? rest.numbers,
    decisions: asked.decisions ?? rest.decisions,
    every: asked.every ?? rest.every,
  };
}

export const sameDashboard = (a: Dashboard, b: Dashboard) =>
  a.every === b.every && JSON.stringify([a.charts, a.numbers, a.decisions]) === JSON.stringify([b.charts, b.numbers, b.decisions]);

/** Stores a choice under a name; other fields of an existing entry stay. */
export function writeSavedDashboard(definition: Definition, name: string, title: string, board: Dashboard): Definition {
  const entries = asRecord(definition.dashboards);
  const { every: _every, ...old } = asRecord(entries[name]);
  const { charts, numbers, decisions, every } = board;
  const entry = { ...old, title, charts, numbers, decisions, ...(every === null ? {} : { every }) };
  return { ...definition, dashboards: { ...entries, [name]: entry } };
}

export function titleDashboard(definition: Definition, name: string, title: string): Definition {
  const entries = asRecord(definition.dashboards);
  return { ...definition, dashboards: { ...entries, [name]: { ...asRecord(entries[name]), title } } };
}

/** A key for the document: letters, digits and underscores of the title, with a number if it is taken. */
export function entryName(title: string, taken: readonly string[], fallback: string): string {
  const base = toName(title).toLowerCase() || fallback;
  let name = base;
  for (let number = 2; taken.includes(name); number += 1) name = `${base}_${number}`;
  return name;
}
