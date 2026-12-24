"use client";

import { Plus, Trash2 } from "lucide-react";
import { useId, useMemo } from "react";
import type { Definition, ValidationIssue } from "@/lib/api";
import { flowEnds, settableConstants, type FlowEnds, type Link } from "@/lib/model-edit";
import { humanize } from "@/lib/names";
import { asList, asRecord, asText } from "@/lib/references";
import { activeName, computedVariables, readRules, type Computed } from "@/lib/rules";
import { findItem, listItems, readGroups, SECTIONS, takenNames, type Item } from "@/lib/structure";
import { readPoints } from "@/lib/table";
import { KIND_NAMES, KindGlyph } from "../diagram/glyphs";
import { Button } from "../ui/button";
import { Notice } from "../ui/feedback";
import { Field, NumberInput, Select, TextInput } from "../ui/field";
import { RuleList } from "../rules/rule-list";
import { asNumberOrText, ExpressionField, NameField } from "./fields";
import { LookupEditor } from "./lookup-editor";
import { RuleForm, type RuleActions } from "./rule-form";
import { TimeForm } from "./time-form";

export type InspectorProps = {
  definition: Definition;
  selection: readonly string[];
  issues: readonly ValidationIssue[];
  links: readonly Link[];
  /** `tag` joins consecutive changes of one field into one step of undo. */
  onField: (id: string, field: string, value: unknown, tag?: string) => void;
  onTime: (field: string, value: string | number | undefined, tag: string) => void;
  onRename: (from: string, to: string) => void;
  onFlowEnd: (flow: string, end: keyof FlowEnds, stock: string | null) => void;
  onRemove: (ids: readonly string[]) => void;
  onSelect: (id: string) => void;
  onOpenSource: () => void;
  rules: RuleActions;
};

export function Inspector(props: InspectorProps) {
  const { definition, selection, onRemove } = props;
  const [id] = selection;
  if (id === undefined) {
    return (
      <div className="flex flex-col gap-3 p-4 text-sm text-muted">
        <p>Select a variable to edit its equation, unit and description.</p>
        <p>
          Pick a tool and press the canvas to add something. Drag with the flow tool to join stocks, and with the influence tool to
          use one variable in the equation of another.
        </p>
        <TimeForm definition={definition} onTime={props.onTime} />
        <RulesSection {...props} />
      </div>
    );
  }
  if (selection.length > 1) {
    return (
      <div className="flex flex-col items-start gap-3 p-4 text-sm">
        <p>{selection.length} variables are selected. Drag one of them to move all.</p>
        <Button size="sm" variant="danger" onClick={() => onRemove(selection)}>
          <Trash2 aria-hidden className="size-4" /> Delete all
        </Button>
      </div>
    );
  }
  const computed = computedVariables(definition).find((variable) => variable.id === id);
  if (computed) return <ComputedForm key={computed.rules.length === 1 ? computed.rules[0] : id} {...props} computed={computed} />;
  const item = findItem(definition, id);
  return item ? <ItemForm key={id} {...props} item={item} /> : <PartForm {...props} id={id} />;
}

/** Rules have no symbol of their own in the diagram, so they are listed where nothing is selected. */
function RulesSection({ definition, onSelect, rules }: InspectorProps) {
  const possible = settableConstants(definition).length > 0;
  return (
    <section aria-label="Rules" className="mt-2 flex flex-col items-start gap-2 border-t border-line pt-4 text-ink">
      <h2>Rules</h2>
      <p className="text-muted">
        A rule gives constants another value while a condition holds{possible ? "." : ". It needs a constant with a single value: add one first."}
      </p>
      <RuleList definition={definition} selected={null} onSelect={onSelect} />
      <Button size="sm" disabled={!possible} onClick={() => rules.onAdd()}>
        <Plus aria-hidden className="size-4" /> Add a rule
      </Button>
    </section>
  );
}

/** What a rule computes is not edited itself: the rule is. */
function ComputedForm({ computed, ...props }: InspectorProps & { computed: Computed }) {
  const { definition, onSelect } = props;
  const owners = readRules(definition).filter((rule) => computed.rules.includes(rule.id));
  if (owners.length === 1) return <RuleForm {...props} rule={owners[0]!} />;
  return (
    <div className="flex flex-col items-start gap-3 p-4 text-sm">
      <h2>{computed.label}</h2>
      <p className="text-muted">Several rules set this value. While more than one is active, the last one counts.</p>
      {owners.map((rule) => (
        <Button key={rule.id} size="sm" onClick={() => onSelect(activeName(rule.id))}>
          Edit “{rule.label}”
        </Button>
      ))}
    </div>
  );
}

function PartForm({ definition, id, onOpenSource }: InspectorProps & { id: string }) {
  const part = readGroups(definition).find((group) => group.id === id);
  if (!part) return null;
  return (
    <div className="flex flex-col items-start gap-3 p-4 text-sm">
      <h2 className="flex items-center gap-2">
        <KindGlyph kind={part.kind} className="size-5" /> {part.label}
      </h2>
      <p className="text-muted">
        {KIND_NAMES[part.kind].one}. {part.detail}.
      </p>
      <details className="w-full">
        <summary className="font-semibold">Its variables, for use in equations</summary>
        <ul className="mt-2 flex flex-col gap-1 font-mono text-[0.8125rem]">
          {part.members.map((member) => (
            <li key={member}>{`${id}.${member.slice(id.length + 1)}`}</li>
          ))}
        </ul>
      </details>
      <p className="text-muted">Move it here. Everything else about it is edited in the source.</p>
      <Button size="sm" onClick={onOpenSource}>
        Edit in the source
      </Button>
    </div>
  );
}

/** Issues of one variable, whatever field of it they name. */
function useIssues(issues: readonly ValidationIssue[], item: Item) {
  return useMemo(() => {
    const own = `${SECTIONS[item.kind]}.${item.id}`;
    return issues.filter(({ path }) => path === own || path.startsWith(`${own}.`) || path.startsWith(`${own}[`));
  }, [issues, item.kind, item.id]);
}

function ItemForm({
  definition,
  item,
  issues,
  links,
  onField,
  onRename,
  onFlowEnd,
  onRemove,
  onSelect,
  onOpenSource,
  rules,
}: InspectorProps & { item: Item }) {
  const { id, kind, fields } = item;
  const own = useIssues(issues, item);
  const problems = useId();
  const set = (field: string) => (value: string) => onField(id, field, value === "" ? undefined : value, `${id}.${field}`);
  const missing = links.filter((link) => link.target === id).map((link) => link.source);
  const names = useMemo(
    () => listItems(definition).filter((other) => other.id !== id && other.kind !== "data").map((other) => other.id).sort(),
    [definition, id],
  );
  const expression = {
    names,
    missing,
    describedBy: own.length > 0 ? problems : undefined,
    invalid: own.length > 0,
    onOpenSource,
  };

  return (
    <div className="flex flex-col gap-4 p-4">
      <div className="flex items-center gap-2">
        <KindGlyph kind={kind} className="size-5" />
        <h2 className="mr-auto min-w-0 truncate">{asText(fields.label) || humanize(id)}</h2>
        <Button variant="quiet" size="icon" aria-label={`Delete ${humanize(id)}`} title="Delete" onClick={() => onRemove([id])}>
          <Trash2 aria-hidden className="size-4" />
        </Button>
      </div>
      {own.length > 0 && (
        <div id={problems}>
          <Notice tone="bad">
            <ul className="flex flex-col gap-1">
              {own.map((issue, index) => (
                <li key={index}>{issue.message}</li>
              ))}
            </ul>
          </Notice>
        </div>
      )}
      <NameField id={id} taken={takenNames(definition)} onRename={(to) => onRename(id, to)} />

      {(kind === "flow" || kind === "auxiliary") && (
        <ExpressionField
          {...expression}
          label="Equation"
          value={fields.equation}
          onChange={(text) => onField(id, "equation", text, `${id}.equation`)}
        />
      )}
      {kind === "stock" && (
        <>
          <ExpressionField
            {...expression}
            label="Initial value"
            value={fields.initial}
            rows={1}
            onChange={(text) => onField(id, "initial", asNumberOrText(text), `${id}.initial`)}
          />
          {fields.net_flow !== undefined ? (
            <ExpressionField
              {...expression}
              label="Net flow"
              value={fields.net_flow}
              onChange={(text) => onField(id, "net_flow", text === "" ? undefined : text, `${id}.net_flow`)}
            />
          ) : (
            <StockFlows fields={fields} />
          )}
          {fields.noise !== undefined && (
            <ExpressionField
              {...expression}
              label="Random disturbance"
              value={fields.noise}
              rows={1}
              onChange={(text) => onField(id, "noise", text === "" ? undefined : text, `${id}.noise`)}
            />
          )}
        </>
      )}
      {kind === "flow" && <FlowEndFields definition={definition} flow={id} onFlowEnd={onFlowEnd} />}
      {kind === "constant" && <ConstantFields item={item} onField={onField} onOpenSource={onOpenSource} />}
      {kind === "constant" && typeof fields.value === "number" && (
        <ConstantRules definition={definition} id={id} onSelect={onSelect} onAdd={rules.onAdd} />
      )}
      {kind === "lookup" && (
        <LookupEditor
          points={readPoints(fields.points)}
          mode={asText(fields.mode) || "linear"}
          onPoints={(points, gesture) => onField(id, "points", points, `${id}.${gesture}`)}
          onMode={(mode) => onField(id, "mode", mode === "linear" ? undefined : mode)}
        />
      )}
      {kind === "data" && (
        <div className="flex flex-col items-start gap-2 text-sm">
          <p className="text-muted">{asList(fields.values).length} measured values.</p>
          <Button size="sm" onClick={onOpenSource}>
            Edit values in the source
          </Button>
        </div>
      )}

      <Field label="Unit">
        <TextInput value={asText(fields.unit)} placeholder="None" onChange={(event) => set("unit")(event.target.value)} />
      </Field>
      <Field label="Shown as">
        <TextInput value={asText(fields.label)} placeholder={humanize(id)} onChange={(event) => set("label")(event.target.value)} />
      </Field>
      <Field label="Description">
        <textarea
          rows={3}
          value={asText(fields.doc)}
          onChange={(event) => set("doc")(event.target.value)}
          className="w-full rounded-md border border-line-strong bg-panel px-2.5 py-2 text-sm"
        />
      </Field>
    </div>
  );
}

function StockFlows({ fields }: { fields: Item["fields"] }) {
  const describe = (side: string) => asList(fields[side]).map((name) => humanize(String(name))).join(", ") || "none";
  return (
    <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
      <dt className="text-muted">Filled by</dt>
      <dd>{describe("inflows")}</dd>
      <dt className="text-muted">Drained by</dt>
      <dd>{describe("outflows")}</dd>
    </dl>
  );
}

function FlowEndFields({
  definition,
  flow,
  onFlowEnd,
}: {
  definition: Definition;
  flow: string;
  onFlowEnd: InspectorProps["onFlowEnd"];
}) {
  const ends = flowEnds(definition, flow);
  const stocks = Object.entries(asRecord(definition.stocks));
  return (
    <div className="grid grid-cols-2 gap-3">
      {(["from", "to"] as const).map((end) => (
        <Field key={end} label={end === "from" ? "From" : "To"}>
          <Select value={ends[end] ?? ""} onChange={(event) => onFlowEnd(flow, end, event.target.value || null)}>
            <option value="">Outside the model</option>
            {stocks.map(([stock, raw]) => (
              <option key={stock} value={stock}>
                {asText(asRecord(raw).label) || humanize(stock)}
              </option>
            ))}
          </Select>
        </Field>
      ))}
    </div>
  );
}

function ConstantRules({
  definition,
  id,
  onSelect,
  onAdd,
}: {
  definition: Definition;
  id: string;
  onSelect: (id: string) => void;
  onAdd: RuleActions["onAdd"];
}) {
  const owners = readRules(definition).filter((rule) => rule.set.some((item) => item.constant === id));
  return (
    <div className="flex flex-wrap items-center gap-2 text-sm">
      {owners.length > 0 && <span className="text-muted">Changed by</span>}
      {owners.map((rule) => (
        <Button key={rule.id} size="sm" onClick={() => onSelect(activeName(rule.id))}>
          {rule.label}
        </Button>
      ))}
      <Button size="sm" variant={owners.length > 0 ? "quiet" : "secondary"} onClick={() => onAdd(id)}>
        <Plus aria-hidden className="size-4" /> {owners.length > 0 ? "Another rule" : "Change it by a rule"}
      </Button>
    </div>
  );
}

function ConstantFields({ item, onField, onOpenSource }: { item: Item } & Pick<InspectorProps, "onField" | "onOpenSource">) {
  const { id, fields } = item;
  if (typeof fields.value !== "number") {
    return (
      <div className="flex flex-col items-start gap-1.5 text-sm">
        <p className="text-muted">This constant has one value for each element.</p>
        <Button size="sm" onClick={onOpenSource}>
          Edit values in the source
        </Button>
      </div>
    );
  }
  const [min, max, step] = asList(fields.range) as (number | undefined)[];
  const range = (low: number | undefined, high: number | undefined) => {
    const next = low === undefined && high === undefined ? undefined : [low ?? 0, high ?? low ?? 0, ...(step === undefined ? [] : [step])];
    onField(id, "range", next, `${id}.range`);
  };
  return (
    <>
      <Field label="Value">
        <NumberInput value={fields.value} onChange={(value) => value !== undefined && onField(id, "value", value, `${id}.value`)} />
      </Field>
      <div className="grid grid-cols-2 gap-3">
        <Field label="Slider from">
          <NumberInput value={min} placeholder="Automatic" onChange={(value) => range(value, max)} />
        </Field>
        <Field label="Slider to">
          <NumberInput value={max} placeholder="Automatic" onChange={(value) => range(min, value)} />
        </Field>
      </div>
    </>
  );
}
