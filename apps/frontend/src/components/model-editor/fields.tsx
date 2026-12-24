"use client";

import { useMemo, useRef, useState } from "react";
import { isPlaceholder, nameProblem, toName } from "@/lib/expression";
import { asText } from "@/lib/references";
import { Button } from "../ui/button";
import { Field, Select, TextInput } from "../ui/field";

export const asNumberOrText = (text: string): number | string =>
  text.trim() !== "" && Number.isFinite(Number(text)) ? Number(text) : text;

/** The name used in equations. It changes when the field is left, because it changes everywhere. */
export function NameField({
  id,
  taken,
  label = "Name in equations",
  refuse,
  onRename,
}: {
  id: string;
  taken: Set<string>;
  label?: string;
  /** A further reason against a new name. */
  refuse?: (name: string) => string | null;
  onRename: (to: string) => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const others = useMemo(() => new Set([...taken].filter((name) => name !== id)), [taken, id]);
  const next = toName(draft ?? id);
  const problem = draft === null || next === id ? null : (nameProblem(next, others) ?? refuse?.(next) ?? null);
  const commit = () => {
    if (draft !== null && !problem && next !== id) onRename(next);
    else setDraft(null);
  };
  return (
    <Field label={label} hint={draft !== null && !problem && next !== draft ? `Will be ${next}` : undefined}>
      <TextInput
        className="font-mono aria-invalid:border-bad"
        spellCheck={false}
        autoCapitalize="off"
        value={draft ?? id}
        aria-invalid={problem !== null || undefined}
        onChange={(event) => setDraft(event.target.value)}
        onBlur={commit}
        onKeyDown={(event) => {
          if (event.key === "Enter") commit();
          if (event.key === "Escape" && draft !== null) {
            event.stopPropagation();
            setDraft(null);
          }
        }}
      />
      {problem && (
        <span role="alert" className="text-xs text-bad">
          {problem}
        </span>
      )}
    </Field>
  );
}

export function ExpressionField({
  label,
  hint,
  value,
  rows = 3,
  names,
  missing,
  invalid,
  describedBy,
  onChange,
  onOpenSource,
}: {
  label: string;
  hint?: string;
  value: unknown;
  rows?: number;
  names: readonly string[];
  missing: readonly string[];
  invalid: boolean;
  describedBy?: string;
  onChange: (text: string) => void;
  onOpenSource: () => void;
}) {
  const area = useRef<HTMLTextAreaElement>(null);
  /** Last selection made by the person; without one, names go to the end. */
  const caret = useRef<[number, number] | null>(null);
  if (typeof value === "object" && value !== null) {
    return (
      <div className="flex flex-col items-start gap-1.5 text-sm">
        <p className="text-muted">{label}: one for each element.</p>
        <Button size="sm" onClick={onOpenSource}>
          Edit in the source
        </Button>
      </div>
    );
  }
  const text = asText(value);
  const insert = (name: string) => {
    const [from, to] = caret.current ?? [text.length, text.length];
    caret.current = null;
    if (isPlaceholder(text)) onChange(name);
    else {
      const before = text.slice(0, from);
      const after = text.slice(to);
      const gap = (side: string, pattern: RegExp) => (side === "" || pattern.test(side) ? "" : " ");
      onChange(before + gap(before, /[\s(,]$/) + name + gap(after, /^[\s),]/) + after);
    }
    area.current?.focus();
  };
  return (
    <div className="flex flex-col gap-1.5">
      <Field label={label} hint={hint}>
        <textarea
          ref={area}
          rows={rows}
          spellCheck={false}
          autoCapitalize="off"
          value={text}
          aria-invalid={invalid || undefined}
          aria-describedby={describedBy}
          onChange={(event) => onChange(event.target.value)}
          onSelect={({ currentTarget }) => {
            caret.current = [currentTarget.selectionStart, currentTarget.selectionEnd];
          }}
          className="w-full rounded-md border border-line-strong bg-panel px-2.5 py-2 font-mono text-[0.8125rem] leading-relaxed aria-invalid:border-bad"
        />
      </Field>
      {missing.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5 text-sm">
          <span className="text-warn">Not used yet:</span>
          {missing.map((name) => (
            <button
              key={name}
              type="button"
              className="rounded-full border border-dashed border-warn px-2.5 py-0.5 font-mono text-[0.8125rem] hover:bg-warn-soft"
              onClick={() => insert(name)}
            >
              Insert {name}
            </button>
          ))}
        </div>
      )}
      <Select
        aria-label={`Insert a variable into ${label.toLowerCase()}`}
        className="!h-8 text-muted"
        value=""
        onChange={(event) => insert(event.target.value)}
      >
        <option value="" disabled>
          Insert a variable
        </option>
        {names.map((name) => (
          <option key={name} value={name}>
            {name}
          </option>
        ))}
      </Select>
    </div>
  );
}
