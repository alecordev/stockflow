"use client";

import { Plus, Trash2 } from "lucide-react";
import { useId, useMemo } from "react";
import type { Definition, ValidationIssue } from "@/lib/api";
import { settableConstants } from "@/lib/model-edit";
import { humanize } from "@/lib/names";
import { asRecord, asText } from "@/lib/references";
import { activeName, constantValue, ruleInWords, ruleIssues, type Rule } from "@/lib/rules";
import { listItems, takenNames } from "@/lib/structure";
import { Button } from "../ui/button";
import { Notice } from "../ui/feedback";
import { Field, Select, TextInput } from "../ui/field";
import { asNumberOrText, ExpressionField, NameField } from "./fields";

export type RuleActions = {
  onAdd: (constant?: string) => void;
  /** `undefined` removes a field. `tag` joins consecutive changes into one step of undo. */
  onChange: (rule: string, field: string, value: unknown, tag?: string) => void;
  onRename: (from: string, to: string) => void;
  onRemove: (rule: string) => void;
};

export function RuleForm({
  definition,
  rule,
  issues,
  rules,
  onOpenSource,
}: {
  definition: Definition;
  rule: Rule;
  issues: readonly ValidationIssue[];
  rules: RuleActions;
  onOpenSource: () => void;
}) {
  const problems = useId();
  const own = ruleIssues(issues, rule);
  const taken = useMemo(() => takenNames(definition), [definition]);
  const names = useMemo(() => listItems(definition).filter((item) => item.kind !== "data").map((item) => item.id).sort(), [definition]);
  const fields = asRecord(asRecord(definition.rules)[rule.id]);
  const change = (field: string, value: unknown) => rules.onChange(rule.id, field, value, `rules.${rule.id}.${field}`);
  const at = (field: string) => own.some((issue) => issue.path.startsWith(`rules.${rule.id}.${field}`));
  const expression = (field: string) => ({
    names,
    missing: [],
    invalid: at(field),
    describedBy: own.length > 0 ? problems : undefined,
    onOpenSource,
  });
  const words = ruleInWords(rule, definition);

  const setAll = (rows: Rule["set"], tag?: string) =>
    rules.onChange(rule.id, "set", Object.fromEntries(rows.map(({ constant, value }) => [constant, asNumberOrText(value)])), tag);
  const free = settableConstants(definition).filter((id) => !rule.set.some((row) => row.constant === id));
  const row = (index: number, next: Partial<Rule["set"][number]>) => rule.set.map((item, place) => (place === index ? { ...item, ...next } : item));
  const labelOf = (id: string) => asText(asRecord(asRecord(definition.constants)[id]).label) || humanize(id);

  return (
    <div className="flex flex-col gap-4 p-4">
      <div className="flex items-center gap-2">
        <h2 className="mr-auto min-w-0 truncate">Rule: {rule.label}</h2>
        <Button variant="quiet" size="icon" aria-label={`Delete the rule ${rule.label}`} title="Delete" onClick={() => rules.onRemove(rule.id)}>
          <Trash2 aria-hidden className="size-4" />
        </Button>
      </div>
      {own.length > 0 ? (
        <div id={problems}>
          <Notice tone="bad">
            <ul className="flex flex-col gap-1">
              {own.map((issue, index) => (
                <li key={index}>{issue.message}</li>
              ))}
            </ul>
          </Notice>
        </div>
      ) : (
        <p className="text-sm text-muted">
          {words.when}. {words.until}.
        </p>
      )}
      <NameField
        id={rule.id}
        taken={taken}
        label="Name"
        refuse={(name) => (taken.has(activeName(name)) ? `The model already has a variable ${activeName(name)}.` : null)}
        onRename={(to) => rules.onRename(rule.id, to)}
      />
      <ExpressionField label="Starts when" rows={2} value={fields.when} onChange={(text) => change("when", text)} {...expression("when")} />
      <ExpressionField
        label="Ends when"
        hint="Empty: as soon as the start condition no longer holds."
        rows={2}
        value={fields.until}
        onChange={(text) => change("until", text === "" ? undefined : text)}
        {...expression("until")}
      />
      <ExpressionField
        label={`Lasts at least${asText(asRecord(definition.time).unit) ? ` (${asText(asRecord(definition.time).unit)})` : ""}`}
        rows={1}
        value={fields.at_least}
        onChange={(text) => change("at_least", text === "" ? undefined : asNumberOrText(text))}
        {...expression("at_least")}
      />
      <fieldset className="flex flex-col gap-3">
        <legend className="mb-2 text-sm font-semibold">While it is active</legend>
        {rule.set.map(({ constant, value }, index) => {
          const normal = constantValue(definition, constant);
          return (
            <div key={constant} className="flex flex-col gap-2 rounded-md border border-line p-3">
              <div className="flex items-end gap-2">
                <div className="min-w-0 flex-1">
                  <Field label="Constant">
                    <Select value={constant} onChange={(event) => setAll(row(index, { constant: event.target.value }))}>
                      {[constant, ...free].map((id) => (
                        <option key={id} value={id}>
                          {labelOf(id)}
                        </option>
                      ))}
                    </Select>
                  </Field>
                </div>
                {rule.set.length > 1 && (
                  <Button variant="quiet" size="icon" aria-label={`Do not change ${labelOf(constant)}`} title="Remove" onClick={() => setAll(rule.set.filter((_, place) => place !== index))}>
                    <Trash2 aria-hidden className="size-4" />
                  </Button>
                )}
              </div>
              <ExpressionField
                label={`Value${normal === null ? "" : ` instead of ${normal}`}`}
                rows={1}
                value={value}
                onChange={(text) => setAll(row(index, { value: text }), `rules.${rule.id}.set.${constant}`)}
                {...expression(`set.${constant}`)}
              />
            </div>
          );
        })}
        {free.length > 0 && (
          <Button size="sm" className="self-start" onClick={() => setAll([...rule.set, { constant: free[0]!, value: String(constantValue(definition, free[0]!) ?? 0) }])}>
            <Plus aria-hidden className="size-4" /> Change another constant
          </Button>
        )}
      </fieldset>
      <Field label="Shown as">
        <TextInput value={asText(fields.label)} placeholder={humanize(rule.id)} onChange={(event) => change("label", event.target.value || undefined)} />
      </Field>
      <Field label="Description">
        <textarea
          rows={3}
          value={asText(fields.doc)}
          onChange={(event) => change("doc", event.target.value || undefined)}
          className="w-full rounded-md border border-line-strong bg-panel px-2.5 py-2 text-sm"
        />
      </Field>
      <p className="text-sm text-muted">
        In equations, <code>{rule.id}.active</code> is 1 while the rule is active and 0 otherwise.
      </p>
    </div>
  );
}
