import { describe, expect, it } from "vitest";
import { readConstants, readScenarios } from "@/lib/definition";
import { fitSettings, presetHref, readPreset, simulationRequest } from "@/lib/run-settings";

const definition = { constants: { a: 1, b: 2 }, scenarios: { fast: { title: "Fast", set: { a: 3 } } } };
const [constants, scenarios] = [readConstants(definition), readScenarios(definition)];

describe("run settings", () => {
  it("drops values and scenarios that the model no longer has", () => {
    const settings = { overrides: { a: 5, b: 2, gone: 1 }, scenarios: ["gone"], time: {}, seed: undefined };
    expect(fitSettings(settings, constants, scenarios)).toMatchObject({ overrides: { a: 5 }, scenarios: ["base"] });
  });

  it("builds a request without empty fields", () => {
    const settings = { overrides: {}, scenarios: ["fast", "base"], time: {}, seed: undefined };
    expect(simulationRequest("m", settings, scenarios)).toEqual({ model_id: "m", kind: "simulate", name: "Base, Fast", scenarios: ["base", "fast"] });
    expect(simulationRequest("m", { ...settings, overrides: { a: 2 }, seed: 4 }, scenarios)).toMatchObject({ overrides: { a: 2 }, seed: 4 });
  });

  it("carries constants in a link and ignores anything else", () => {
    const link = new URL(presetHref("a b", { "k[x]": 0.5 }), "http://x");
    expect(link.pathname).toBe("/models/a%20b");
    expect(readPreset(link.searchParams.get("set"))).toEqual({ "k[x]": 0.5 });
    for (const text of [null, "", "{", "[1]", "3", '{"a":"x"}']) expect(readPreset(text)).toEqual({});
  });
});
