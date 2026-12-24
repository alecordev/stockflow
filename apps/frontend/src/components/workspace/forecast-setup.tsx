"use client";

import { X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import type { CalibrationSpec, ForecastSpec } from "@/lib/api";
import { calendarFrom, formatDate, parseDate, timeText, type Calendar } from "@/lib/dates";
import { defaultCutoffs, readNamedSpecs, readTime } from "@/lib/definition";
import { plural } from "@/lib/format";
import { humanize } from "@/lib/names";
import { buildForecast } from "@/lib/specs";
import { Button } from "../ui/button";
import { Notice } from "../ui/feedback";
import { Field, NumberInput, Select } from "../ui/field";
import type { Choice, SetupProps } from "./run-panel";
import { SpecChoice } from "./spec-choice";
import { AddButton } from "./spec-parts";

function summarize(spec: Partial<ForecastSpec>, calendar: Calendar | null): string {
  const write = (value: number | string): string => {
    if (typeof value === "number") return timeText(value, "", calendar);
    const stamp = parseDate(value);
    return stamp === null ? value : formatDate(stamp, value.length > 10);
  };
  const cutoffs = (spec.cutoffs ?? []).map(write);
  return `Calibrates “${humanize(spec.calibration ?? "")}” with the data up to ${cutoffs.join(", ")}, then predicts the rest`;
}

/** Would the model have predicted the data? Calibrates on the early part and scores the rest. */
export function ForecastSetup({ definition, onChange }: SetupProps<ForecastSpec>) {
  const named = useMemo(() => readNamedSpecs<ForecastSpec>(definition, "forecasts"), [definition]);
  const calibrations = useMemo(() => readNamedSpecs<CalibrationSpec>(definition, "calibration"), [definition]);
  const time = useMemo(() => readTime(definition), [definition]);
  const calendar = useMemo(() => calendarFrom(time), [time]);
  const [name, setName] = useState<string | null>(named[0]?.name ?? null);
  const suggest = (wanted: string) => {
    const spec = calibrations.find((item) => item.name === wanted)?.spec;
    return defaultCutoffs(definition, (spec?.observations ?? []).map((item) => item.data));
  };
  const [calibration, setCalibration] = useState(calibrations[0]?.name ?? "");
  const [cutoffs, setCutoffs] = useState<(number | undefined)[]>(() => suggest(calibration));
  const [horizon, setHorizon] = useState<number | undefined>(undefined);

  const result = useMemo<Choice<ForecastSpec>>(() => {
    if (name !== null) return { value: name, problem: null };
    if (calibrations.length === 0) return { value: null, problem: "Write a calibration into the model first." };
    const { spec, problem } = buildForecast({ calibration, cutoffs, horizon, time });
    return spec ? { value: spec, problem: null } : { value: null, problem };
  }, [name, calibrations, calibration, cutoffs, horizon, time]);
  useEffect(() => onChange(result), [result, onChange]);

  return (
    <div className="flex flex-col gap-4 p-4">
      <SpecChoice
        legend="Forecast check"
        value={name}
        onChange={setName}
        names={named.map(({ name: id, spec }) => ({ name: id, summary: summarize(spec, calendar) }))}
      />
      <p className="text-sm text-muted">
        Hides the later measurements, estimates the constants from the earlier ones, and compares the prediction with what was hidden.
      </p>
      {name === null && calibrations.length === 0 && (
        <Notice tone="info">
          A forecast check repeats a calibration of the model, and this model has none. Write one under{" "}
          <code className="font-mono">calibration</code> in the source, with its measurements and constants.
        </Notice>
      )}
      {name === null && calibrations.length > 0 && (
        <>
          <Field label="Calibration" hint={`${plural(Object.keys(calibrations.find((item) => item.name === calibration)?.spec.parameters ?? {}).length, "constant")} estimated each time`}>
            <Select
              value={calibration}
              onChange={(event) => {
                setCalibration(event.target.value);
                setCutoffs(suggest(event.target.value));
              }}
            >
              {calibrations.map((item) => (
                <option key={item.name} value={item.name}>
                  {humanize(item.name)}
                </option>
              ))}
            </Select>
          </Field>
          <fieldset className="flex flex-col gap-2">
            <legend className="mb-1 text-sm text-muted">Use the data up to{time.unit && ` (${time.unit})`}</legend>
            {cutoffs.map((value, index) => (
              <div key={index} className="flex items-center gap-2">
                <NumberInput
                  aria-label={`Cutoff ${index + 1}`}
                  className="!w-28"
                  value={value}
                  onChange={(next) => setCutoffs(cutoffs.map((old, at) => (at === index ? next : old)))}
                />
                {calendar && value !== undefined && <span className="text-sm text-muted">{timeText(value, "", calendar)}</span>}
                {cutoffs.length > 1 && (
                  <Button
                    variant="quiet"
                    size="icon"
                    className="ml-auto !size-7"
                    aria-label={`Remove cutoff ${index + 1}`}
                    title="Remove"
                    onClick={() => setCutoffs(cutoffs.filter((_, at) => at !== index))}
                  >
                    <X aria-hidden className="size-4" />
                  </Button>
                )}
              </div>
            ))}
            <AddButton disabled={cutoffs.length >= 20} onClick={() => setCutoffs([...cutoffs, undefined])}>
              Add another check
            </AddButton>
          </fieldset>
          <Field label={`Predict this far${time.unit && ` (${time.unit})`}`} hint="Each check calibrates again, so several take longer.">
            <NumberInput value={horizon} placeholder="To the end of the run" onChange={setHorizon} />
          </Field>
        </>
      )}
    </div>
  );
}
