"use client";

import { useMemo, useState } from "react";
import type { ModelDetail, Tipping, TippingQuery } from "@/lib/api";
import { CHART_THEMES } from "@/lib/chart-theme";
import { readConstants, type Constant } from "@/lib/definition";
import { formatNumber, plural } from "@/lib/format";
import { useThemeName } from "@/lib/hooks";
import { humanize } from "@/lib/names";
import { useGraph, useTipping } from "@/lib/queries";
import { POINT_KINDS, settled } from "@/lib/tipping";
import { bifurcationOption } from "../charts/analysis-options";
import { ChartCard, DataTable } from "../charts/chart-card";
import { EChart } from "../charts/echart";
import { Button } from "../ui/button";
import { ErrorNotice, Loading, Notice } from "../ui/feedback";
import { Field, NumberInput, Select } from "../ui/field";

/** How the states of balance move when a constant changes, and where they appear or vanish. */
export function TippingPanel({ model, overrides }: { model: ModelDetail; overrides: Record<string, number> }) {
  const constants = useMemo(() => readConstants(model.definition), [model.definition]);
  const [id, setId] = useState(constants[0]?.id ?? "");
  const constant = constants.find((item) => item.id === id);
  const [range, setRange] = useState<{ from: number | undefined; to: number | undefined }>({ from: constant?.min, to: constant?.max });
  const [asked, setAsked] = useState<TippingQuery | null>(null);
  const answer = useTipping(model.id, asked);
  if (!constant) return null;

  const others = Object.fromEntries(Object.entries(overrides).filter(([name]) => name !== id));
  const changed = Object.keys(others).length;
  const usable = range.from !== undefined && range.to !== undefined && range.to > range.from;
  const wanted: TippingQuery | null = usable ? { parameter: id, from: range.from!, to: range.to!, overrides: others } : null;
  const outdated = asked === null || JSON.stringify(asked) !== JSON.stringify(wanted);
  const present = overrides[id] ?? constant.value;

  return (
    <section aria-labelledby="tipping" className="flex flex-col items-start gap-3">
      <h2 id="tipping">Tipping points</h2>
      <p className="max-w-[75ch] text-sm text-muted">
        How the points of balance move while one constant changes, and at which value the behaviour turns into another.
        {changed > 0 && ` Uses your ${plural(changed, "other changed constant")}.`}
      </p>
      <form
        className="grid w-full max-w-2xl grid-cols-2 items-end gap-3 sm:grid-cols-[minmax(0,1fr)_6.5rem_6.5rem_auto]"
        onSubmit={(event) => {
          event.preventDefault();
          setAsked(wanted);
        }}
      >
        <div className="max-sm:col-span-2">
          <Field label="Constant to change">
            <Select
              value={id}
              onChange={(event) => {
                const next = constants.find((item) => item.id === event.target.value)!;
                setId(next.id);
                setRange({ from: next.min, to: next.max });
              }}
            >
              {constants.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.label}
                </option>
              ))}
            </Select>
          </Field>
        </div>
        <Field label="From">
          <NumberInput value={range.from} onChange={(from) => setRange({ ...range, from })} />
        </Field>
        <Field label="To">
          <NumberInput value={range.to} onChange={(to) => setRange({ ...range, to })} />
        </Field>
        <Button type="submit" className="!h-9 max-sm:col-span-2" disabled={!usable || !outdated || answer.isFetching}>
          {asked && outdated ? "Compute again" : "Compute"}
        </Button>
      </form>
      {!usable && <p className="text-sm text-bad">Enter an end above the start.</p>}
      {answer.isFetching && <Loading what="tipping points" />}
      {answer.isError && !answer.isFetching && <ErrorNotice title="There is no answer for this model" error={answer.error} />}
      {answer.data && !answer.isFetching && (
        <div className={`flex w-full flex-col gap-3 ${outdated ? "opacity-60" : ""}`}>
          <TippingAnswer
            key={`${answer.data.parameter}:${answer.dataUpdatedAt}`}
            modelId={model.id}
            tipping={answer.data}
            constant={constants.find((item) => item.id === answer.data.parameter) ?? constant}
            present={answer.data.parameter === id ? present : NaN}
          />
        </div>
      )}
    </section>
  );
}

function TippingAnswer({ modelId, tipping, constant, present }: { modelId: string; tipping: Tipping; constant: Constant; present: number }) {
  const theme = CHART_THEMES[useThemeName()];
  const graph = useGraph(modelId);
  const [stock, setStock] = useState(tipping.stocks[0] ?? "");
  const describe = (id: string) => {
    const base = graph.data?.nodes.find((node) => node.id === id) ?? graph.data?.nodes.find((node) => node.id === id.split("[")[0]);
    const element = /\[(.*)\]$/.exec(id)?.[1];
    const label = base?.label ?? humanize(id.split("[")[0]!);
    return { label: element ? `${label} [${element}]` : label, unit: base?.unit ?? "" };
  };
  const { label, unit } = describe(stock);
  const axis = constant.unit ? `${constant.label} (${constant.unit})` : constant.label;
  const option = useMemo(
    () => bifurcationOption({ tipping, stock, axis, label, present }, theme),
    [tipping, stock, axis, label, present, theme],
  );
  const kinds = new Set(tipping.branches.flatMap((branch) => settled(branch.stability)));
  const marked = [...new Set(tipping.points.map((point) => point.kind))];
  const color = theme.series[0]!;
  const at = (value: number) => `${formatNumber(value)}${constant.unit ? ` ${constant.unit}` : ""}`;

  const incomplete = !tipping.complete && (
    <Notice tone="warn">
      <p className="font-semibold">The search stopped early</p>
      <p>{tipping.message || "It took too long, so parts of the picture may be missing. Choose a narrower range."}</p>
    </Notice>
  );
  if (tipping.branches.length === 0) {
    return (
      <>
        {incomplete}
        {tipping.complete && (
          <Notice tone="info">{tipping.message || "No point of balance was found in this range, so there is nothing that could tip."}</Notice>
        )}
      </>
    );
  }
  return (
    <>
      {incomplete}
      {tipping.complete && tipping.message && <Notice tone="info">{tipping.message}</Notice>}
      <ChartCard
        title={`Balance of ${label}`}
        unit={unit}
        table={() => (
          <DataTable
            caption={`States of balance of ${label} by ${constant.label}`}
            columns={[axis, label, "Stability"]}
            rows={tipping.branches.flatMap((branch) =>
              branch.parameter.map((value, index) => [formatNumber(value), formatNumber(branch.values[stock]?.[index]), branch.stability[index] ?? ""]),
            )}
          />
        )}
      >
        {tipping.stocks.length > 1 && (
          <div className="mb-2 max-w-64">
            <Field label="Stock">
              <Select value={stock} onChange={(event) => setStock(event.target.value)}>
                {tipping.stocks.map((item) => (
                  <option key={item} value={item}>
                    {describe(item).label}
                  </option>
                ))}
              </Select>
            </Field>
          </div>
        )}
        <ul className="flex flex-wrap gap-x-4 gap-y-1 text-sm text-muted">
          {kinds.has("stable") && <Key swatch={<span className="w-6 border-t-[3px]" style={{ borderColor: color }} />}>Stable: the model settles here</Key>}
          {(kinds.has("unstable") || kinds.has("saddle")) && (
            <Key swatch={<span className="w-6 border-t-2 border-dashed" style={{ borderColor: color }} />}>Unstable: it moves away</Key>
          )}
          {kinds.has("neutral") && <Key swatch={<span className="w-6 border-t-2 border-dotted" style={{ borderColor: color }} />}>Neither</Key>}
          {tipping.cycles && <Key swatch={<span className="size-3 rounded-[3px]" style={{ background: color, opacity: 0.35 }} />}>Swings between these values</Key>}
          {marked.map((kind) => (
            <Key key={kind} swatch={<Mark kind={kind} />}>
              {POINT_KINDS[kind].name}
            </Key>
          ))}
          {present >= tipping.from && present <= tipping.to && (
            <Key swatch={<span className="h-4 border-l-2 border-dashed border-muted" />}>Now, {at(present)}</Key>
          )}
        </ul>
        <EChart
          option={option}
          className="h-80"
          label={`States of balance of ${label} for ${constant.label} from ${formatNumber(tipping.from)} to ${formatNumber(tipping.to)}, with ${plural(tipping.points.length, "marked point")}`}
        />
        {tipping.points.length === 0 ? (
          <p className="text-sm">The behaviour does not change in this range: there is no tipping point.</p>
        ) : (
          <ol className="mt-1 flex flex-col gap-2 text-sm">
            {tipping.points.map((point, index) => (
              <li key={index} className="grid grid-cols-[1.25rem_minmax(0,1fr)] gap-x-2">
                <span className="tabular font-bold">{index + 1}</span>
                <span>
                  <span className="font-semibold">
                    {POINT_KINDS[point.kind].name} at {at(point.parameter)}.
                  </span>{" "}
                  {point.message || POINT_KINDS[point.kind].meaning}
                </span>
              </li>
            ))}
          </ol>
        )}
      </ChartCard>
    </>
  );
}

function Key({ swatch, children }: { swatch: React.ReactNode; children: React.ReactNode }) {
  return (
    <li className="flex items-center gap-2">
      <span aria-hidden className="flex items-center">
        {swatch}
      </span>
      {children}
    </li>
  );
}

function Mark({ kind }: { kind: Tipping["points"][number]["kind"] }) {
  return (
    <svg viewBox="0 0 12 12" className="size-3 fill-ink">
      {kind === "fold" && <path d="M6 1l5 10H1z" />}
      {kind === "hopf" && <path d="M6 0l6 6-6 6-6-6z" />}
      {kind === "branch" && <path d="M1 1h10v10H1z" />}
    </svg>
  );
}
