"use client";

import type { TimeOverrides } from "@/lib/api";
import type { TimeSettings } from "@/lib/definition";
import { calendarFrom, timeText } from "@/lib/dates";
import { formatNumber } from "@/lib/format";
import { Field, NumberInput, Select } from "../ui/field";

const METHODS = [
  { value: "euler", label: "Euler" },
  { value: "heun", label: "Heun" },
  { value: "rk4", label: "Runge-Kutta 4" },
  { value: "rk45", label: "Runge-Kutta 45, adaptive" },
  { value: "stiff", label: "Stiff, adaptive" },
];

export function TimeSettingsForm({
  time,
  overrides,
  onChange,
  seed,
  onSeed,
}: {
  time: TimeSettings;
  overrides: TimeOverrides;
  onChange: (overrides: TimeOverrides) => void;
  seed: number | undefined;
  onSeed: (seed: number | undefined) => void;
}) {
  const set = (key: keyof TimeOverrides, value: number | string | undefined, original: number | string | null) => {
    const next: TimeOverrides = { ...overrides, [key]: value };
    if (value === undefined || value === original) delete next[key];
    onChange(next);
  };
  const start = overrides.start ?? time.start;
  const stop = overrides.stop ?? time.stop;
  const calendar = calendarFrom({ ...time, step: overrides.step ?? time.step });
  const dateOf = (value: number) => (calendar ? timeText(value, "", calendar) : undefined);
  return (
    <details className="group p-4">
      <summary className="font-semibold">
        Time and method
        <span className="ml-2 text-sm font-normal text-muted">
          {formatNumber(start)} to {formatNumber(stop)} {time.unit}
        </span>
        {calendar && (
          <span className="block pl-4 text-sm font-normal text-muted">
            {dateOf(start)} to {dateOf(stop)}
          </span>
        )}
      </summary>
      <div className="mt-3 grid grid-cols-2 gap-3">
        <Field label="Start" hint={dateOf(start)}>
          <NumberInput value={start} onChange={(value) => set("start", value, time.start)} />
        </Field>
        <Field label="Stop" hint={dateOf(stop)}>
          <NumberInput value={stop} onChange={(value) => set("stop", value, time.stop)} />
        </Field>
        <Field label="Step">
          <NumberInput value={overrides.step ?? time.step} onChange={(value) => set("step", value, time.step)} />
        </Field>
        <Field label="Save every">
          <NumberInput
            value={overrides.save_step ?? time.saveStep ?? undefined}
            placeholder="Each step"
            onChange={(value) => set("save_step", value, time.saveStep)}
          />
        </Field>
        <Field label="Method">
          <Select value={overrides.method ?? time.method} onChange={(event) => set("method", event.target.value, time.method)}>
            {METHODS.map((method) => (
              <option key={method.value} value={method.value}>
                {method.label}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Noise seed">
          <NumberInput value={seed} placeholder="From model" onChange={onSeed} />
        </Field>
      </div>
      {stop <= start && <p className="mt-2 text-sm text-bad">Stop must be later than start.</p>}
    </details>
  );
}
