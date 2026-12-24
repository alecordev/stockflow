"use client";

import type { Definition } from "@/lib/api";
import { calendarFrom, calendarUnit, CALENDAR_UNITS, timeText } from "@/lib/dates";
import { readTime } from "@/lib/definition";
import { Button } from "../ui/button";
import { Field, NumberInput, TextInput } from "../ui/field";

/** Time axis of the model, with the calendar date at time 0. Shown while no variable is selected. */
export function TimeForm({
  definition,
  onTime,
}: {
  definition: Definition;
  /** `tag` joins consecutive changes of one field into one step of undo. */
  onTime: (field: string, value: string | number | undefined, tag: string) => void;
}) {
  const time = readTime(definition);
  const calendar = calendarFrom(time);
  const usable = calendarUnit(time.unit) !== null;
  const set = (field: string) => (value: string | number | undefined) => onTime(field, value, `time:${field}`);
  // A number that was deleted while typing must not reach the model as a default.
  const number = (field: string) => (value: number | undefined) => value !== undefined && set(field)(value);
  const hint = (value: number) => (calendar ? timeText(value, "", calendar) : undefined);
  const withTime = time.origin !== null && time.origin.length > 10;
  return (
    <section aria-labelledby="time-form" className="mt-2 flex flex-col gap-3 border-t border-line pt-4 text-ink">
      <h2 id="time-form" className="text-[0.9375rem]">
        Time of the model
      </h2>
      <div className="grid grid-cols-2 items-start gap-3">
        <Field label="Start" hint={hint(time.start)}>
          <NumberInput value={time.start} onChange={number("start")} />
        </Field>
        <Field label="Stop" hint={hint(time.stop)}>
          <NumberInput value={time.stop} onChange={number("stop")} />
        </Field>
        <Field label="Step">
          <NumberInput value={time.step} onChange={number("step")} />
        </Field>
        <Field label="Unit">
          <TextInput value={time.unit} list="time-units" onChange={(event) => set("unit")(event.target.value)} />
        </Field>
      </div>
      <datalist id="time-units">
        {CALENDAR_UNITS.map((unit) => (
          <option key={unit} value={unit} />
        ))}
      </datalist>
      <Field
        label="Calendar date at time 0"
        hint={
          usable
            ? "Results then show dates. The equations still count in numbers."
            : "Dates need a unit of the calendar: second, minute, hour, day, week, month, quarter or year."
        }
      >
        <TextInput
          type={withTime ? "text" : "date"}
          disabled={!usable && time.origin === null}
          value={time.origin ?? ""}
          onChange={(event) => set("origin")(event.target.value)}
        />
      </Field>
      {time.origin !== null && (
        <Button size="sm" className="self-start" onClick={() => set("origin")(undefined)}>
          Show numbers instead of dates
        </Button>
      )}
    </section>
  );
}
