import type { RunKind, RunRequest, TimeOverrides } from "./api";
import type { Constant, Scenario } from "./definition";

/** What a person has set next to a model; shared by normal and live runs. */
export type RunSettings = {
  overrides: Record<string, number>;
  scenarios: readonly string[];
  time: TimeOverrides;
  seed: number | undefined;
};

/** Settings that still make sense after the model was changed. */
export function fitSettings(settings: RunSettings, constants: readonly Constant[], scenarios: readonly Scenario[]): RunSettings {
  const values = new Map(constants.map((constant) => [constant.id, constant.value]));
  const overrides = Object.entries(settings.overrides).filter(([id, value]) => values.has(id) && values.get(id) !== value);
  const chosen = settings.scenarios.filter((name) => scenarios.some((scenario) => scenario.name === name));
  return { ...settings, overrides: Object.fromEntries(overrides), scenarios: chosen.length > 0 ? chosen : ["base"] };
}

/** The fields of a request that every kind of run shares. */
export function commonRequest({ overrides, time, seed }: RunSettings): Pick<RunRequest, "overrides" | "time" | "seed"> {
  return {
    ...(Object.keys(overrides).length > 0 ? { overrides } : {}),
    ...(Object.keys(time).length > 0 ? { time } : {}),
    ...(seed === undefined ? {} : { seed }),
  };
}

export function simulationRequest(modelId: string, settings: RunSettings, scenarios: readonly Scenario[]): RunRequest {
  const chosen = scenarios.filter((item) => settings.scenarios.includes(item.name));
  return {
    model_id: modelId,
    kind: "simulate",
    name: chosen.map((item) => item.title).join(", "),
    ...commonRequest(settings),
    scenarios: chosen.map((item) => item.name),
  };
}

/** Constants carried by a link such as `/models/x?set={"rate":0.2}`; anything else is ignored. */
export function readPreset(text: string | null | undefined): Record<string, number> {
  if (!text) return {};
  try {
    const value: unknown = JSON.parse(text);
    if (typeof value !== "object" || value === null || Array.isArray(value)) return {};
    return Object.fromEntries(
      Object.entries(value).filter((entry): entry is [string, number] => typeof entry[1] === "number" && Number.isFinite(entry[1])),
    );
  } catch {
    return {};
  }
}

/** What a link such as `/models/x?run=calibrate&data=cases` asks the run settings to open with. */
export type RunIntent = { kind: RunKind; measured?: string[] };

const KINDS: readonly RunKind[] = ["simulate", "sensitivity", "optimize", "calibrate", "policy", "test", "forecast", "discover", "information"];

export function readIntent(run: unknown, data: unknown): RunIntent | null {
  const kind = KINDS.find((item) => item === run);
  if (!kind) return null;
  const measured = typeof data === "string" ? data.split(",").filter(Boolean) : [];
  return measured.length > 0 ? { kind, measured } : { kind };
}

export const calibrateHref = (modelId: string, series: readonly string[]) =>
  `/models/${encodeURIComponent(modelId)}?run=calibrate&data=${series.map(encodeURIComponent).join(",")}`;

export const presetHref = (modelId: string, values: Record<string, number>) =>
  `/models/${encodeURIComponent(modelId)}?set=${encodeURIComponent(JSON.stringify(values))}`;
