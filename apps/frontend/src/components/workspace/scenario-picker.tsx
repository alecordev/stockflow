"use client";

import type { Scenario } from "@/lib/definition";
import { formatNumber } from "@/lib/format";
import { humanize } from "@/lib/names";

export function ScenarioPicker({
  scenarios,
  chosen,
  onChange,
}: {
  scenarios: readonly Scenario[];
  chosen: readonly string[];
  onChange: (names: readonly string[]) => void;
}) {
  const toggle = (name: string) => {
    const next = scenarios
      .map((scenario) => scenario.name)
      .filter((item) => (item === name ? !chosen.includes(item) : chosen.includes(item)));
    if (next.length > 0) onChange(next);
  };
  return (
    <fieldset className="p-4">
      <legend className="float-left mb-2 w-full font-semibold">Scenarios</legend>
      <ul className="clear-both flex flex-col gap-1">
        {scenarios.map((scenario) => {
          const changes = Object.entries(scenario.overrides);
          return (
            <li key={scenario.name}>
              <label className="flex items-start gap-2.5 py-1">
                <input
                  type="checkbox"
                  className="mt-1 size-4 shrink-0 accent-ink"
                  checked={chosen.includes(scenario.name)}
                  onChange={() => toggle(scenario.name)}
                />
                <span className="min-w-0 text-sm">
                  <span className="block font-semibold">{scenario.title}</span>
                  <span className="block text-muted">
                    {changes.length === 0
                      ? "Constants as defined in the model"
                      : changes.map(([id, value]) => `${humanize(id)} ${formatNumber(value)}`).join(", ")}
                  </span>
                </span>
              </label>
            </li>
          );
        })}
      </ul>
    </fieldset>
  );
}
