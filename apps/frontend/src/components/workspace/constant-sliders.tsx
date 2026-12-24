"use client";

import { RotateCcw } from "lucide-react";
import type { Constant } from "@/lib/definition";
import { Button } from "../ui/button";
import { NumberInput } from "../ui/field";

type Overrides = Record<string, number>;

export function ConstantSliders({
  constants,
  overrides,
  onChange,
  title = "Constants",
}: {
  constants: readonly Constant[];
  overrides: Overrides;
  onChange: (overrides: Overrides) => void;
  title?: string;
}) {
  const set = (constant: Constant, value: number) => {
    const next = { ...overrides };
    if (value === constant.value) delete next[constant.id];
    else next[constant.id] = value;
    onChange(next);
  };
  return (
    <section aria-label={title} className="p-4">
      <div className="mb-2 flex min-h-8 items-center">
        <h2 className="mr-auto text-[0.9375rem]">{title}</h2>
        {Object.keys(overrides).length > 0 && (
          <Button variant="quiet" size="sm" onClick={() => onChange({})}>
            Reset all
          </Button>
        )}
      </div>
      {constants.length === 0 && <p className="text-sm text-muted">This model has no constants.</p>}
      <ul className="flex flex-col gap-3.5">
        {constants.map((constant) => (
          <ConstantSlider
            key={constant.id}
            constant={constant}
            value={overrides[constant.id] ?? constant.value}
            onChange={(value) => set(constant, value)}
          />
        ))}
      </ul>
    </section>
  );
}

function ConstantSlider({
  constant,
  value,
  onChange,
}: {
  constant: Constant;
  value: number;
  onChange: (value: number) => void;
}) {
  const { id, label, unit, doc, step } = constant;
  const changed = value !== constant.value;
  // A typed value may lie outside the usual range; the slider then stretches to include it.
  const min = Math.min(constant.min, value);
  const max = Math.max(constant.max, value);
  const fill = max > min ? ((value - min) / (max - min)) * 100 : 0;
  return (
    <li>
      <div className="flex items-center gap-1.5 text-sm">
        <label htmlFor={`constant-${id}`} title={doc || undefined} className={`mr-auto min-w-0 leading-tight ${changed ? "font-semibold" : ""}`}>
          {label}
          {unit && <span className="ml-1.5 font-normal text-muted">{unit}</span>}
        </label>
        {changed && (
          <Button
            variant="quiet"
            size="icon"
            className="size-7"
            aria-label={`Reset ${label}`}
            title={`Reset to ${constant.value}`}
            onClick={() => onChange(constant.value)}
          >
            <RotateCcw aria-hidden className="size-3.5" />
          </Button>
        )}
        <NumberInput
          aria-label={`${label}, value`}
          className="!h-8 !w-24 text-right"
          value={value}
          onChange={(next) => next !== undefined && onChange(next)}
        />
      </div>
      <input
        id={`constant-${id}`}
        type="range"
        className="slider"
        min={min}
        max={max}
        step="any"
        value={value}
        style={{ "--fill": `${fill}%` } as React.CSSProperties}
        onChange={(event) => onChange(snap(Number(event.target.value), constant.min, step, max))}
        onKeyDown={(event) => {
          const direction = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1 }[event.key];
          if (!direction) return;
          event.preventDefault();
          onChange(snap(Math.min(max, Math.max(min, value + direction * step)), constant.min, step, max));
        }}
      />
    </li>
  );
}

/** Nearest step from the range start, without binary rounding noise such as 0.30000000000000004. */
function snap(value: number, origin: number, step: number, max: number): number {
  if (value >= max) return max;
  return Number((origin + Math.round((value - origin) / step) * step).toPrecision(10));
}
