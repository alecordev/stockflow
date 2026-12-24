"use client";

import { useMemo, useState } from "react";
import type { DiscoverResult, DiscoveryBox } from "@/lib/api";
import { CHART_THEMES } from "@/lib/chart-theme";
import { boxQuality, boxSentence, conditionsOf, extentOf, mainParameters, noBoxReason, outcomeText, rangeBars } from "@/lib/discovery";
import { formatNumber, formatPercent, plural } from "@/lib/format";
import { useThemeName } from "@/lib/hooks";
import { createLabelLookup, type LabelLookup } from "@/lib/names";
import { conditionsOption, tradeoffPathOption, type ScatterAxis } from "../charts/analysis-options";
import { ChartCard, DataTable } from "../charts/chart-card";
import { EChart } from "../charts/echart";
import { Empty, Notice } from "../ui/feedback";
import { Field, Select } from "../ui/field";

/** The conditions under which an outcome happens, as sentences first and as charts below. */
export function DiscoverView({ result }: { result: DiscoverResult }) {
  const labels = useMemo(() => createLabelLookup(result.variables), [result.variables]);
  const [chosen, setChosen] = useState(0);
  const box = result.boxes[chosen];
  const none = noBoxReason(result);
  const all = result.samples.of_interest.length;
  return (
    <>
      <p className="max-w-[75ch]">
        When is the <strong className="font-semibold">{outcomeText({ ...result.outcome, label: labels(result.outcome.variable).label })}</strong>? That happened in {result.of_interest} of{" "}
        {plural(all, "run")}
        {all > 0 && ` (${formatPercent(result.of_interest / all)})`}.
      </p>
      {result.failed_runs > 0 && (
        <Notice tone="warn">{plural(result.failed_runs, "run")} failed and are left out of the figures below.</Notice>
      )}
      {none && (
        <Empty title={none.title}>
          <p className="max-w-[75ch] text-muted">{none.text}</p>
        </Empty>
      )}
      {result.boxes.length > 0 && (
        <fieldset className="flex flex-col gap-3">
          <legend className="mb-3 text-[1.0625rem] font-semibold">
            {result.boxes.length === 1 ? "It happens mostly when" : `It happens mostly under one of ${result.boxes.length} sets of conditions`}
          </legend>
          {result.boxes.map((item, index) => (
            <BoxCard
              key={index}
              box={item}
              number={index + 1}
              only={result.boxes.length === 1}
              checked={index === chosen}
              onChoose={() => setChosen(index)}
              result={result}
              labels={labels}
            />
          ))}
        </fieldset>
      )}
      {all > 0 && (
        <div className="grid grid-cols-[minmax(0,1fr)] items-start gap-4 lg:grid-cols-2">
          <Ranges result={result} box={box} labels={labels} />
          <Scatter key={chosen} result={result} box={box} labels={labels} />
          {result.path.length > 1 && box && <Path result={result} />}
        </div>
      )}
    </>
  );
}

function BoxCard({
  box,
  number,
  only,
  checked,
  onChoose,
  result,
  labels,
}: {
  box: DiscoveryBox;
  number: number;
  only: boolean;
  checked: boolean;
  onChoose: () => void;
  result: DiscoverResult;
  labels: LabelLookup;
}) {
  const quality = boxQuality(box, result);
  const doubtful = conditionsOf(box, labels).filter((item) => item.doubtful);
  const body = (
    <span className="flex min-w-0 flex-1 flex-col gap-2">
      <span className="text-lg leading-snug font-bold text-balance">{boxSentence(box, labels)}</span>
      <span className="grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
        <span>
          <span className="font-semibold">Coverage {formatPercent(box.coverage)}.</span> <span className="text-muted">{quality.coverage}</span>
        </span>
        <span>
          <span className="font-semibold">Density {formatPercent(box.density)}.</span> <span className="text-muted">{quality.density}</span>
        </span>
      </span>
      {doubtful.length > 0 && (
        <span className="text-sm text-warn">
          The {doubtful.length === 1 ? "limit" : "limits"} on {doubtful.map((item) => item.label).join(", ")} may be chance.
        </span>
      )}
    </span>
  );
  const frame = "flex items-start gap-3 rounded-lg border bg-panel p-4";
  if (only) return <div className={`${frame} border-line`}>{body}</div>;
  return (
    <label className={`${frame} has-focus-visible:outline-2 has-focus-visible:outline-dye ${checked ? "border-ink" : "border-line"}`}>
      <input type="radio" name="box" className="mt-1.5 size-4 shrink-0 accent-ink" checked={checked} onChange={onChoose} aria-label={`Conditions ${number}`} />
      {body}
    </label>
  );
}

function Ranges({ result, box, labels }: { result: DiscoverResult; box: DiscoveryBox | undefined; labels: LabelLookup }) {
  const bars = useMemo(() => rangeBars(result, box, labels), [result, box, labels]);
  const theme = CHART_THEMES[useThemeName()];
  return (
    <ChartCard
      title={box ? "Range of each constant" : "Constants by importance"}
      table={() => (
        <DataTable
          caption="Range of each constant and its importance"
          columns={["Constant", "From", "To", "Condition", "Importance"]}
          rows={bars.map((bar) => [
            bar.unit ? `${bar.label} (${bar.unit})` : bar.label,
            formatNumber(bar.min),
            formatNumber(bar.max),
            bar.text,
            formatPercent(bar.importance),
          ])}
        />
      )}
    >
      {box && (
        <ul className="flex flex-wrap gap-x-4 text-sm text-muted">
          <li className="flex items-center gap-2">
            <span aria-hidden className="size-3 rounded-[3px]" style={{ background: theme.series[0] }} /> Under the conditions
          </li>
          <li className="flex items-center gap-2">
            <span aria-hidden className="size-3 rounded-[3px] border border-line-strong bg-sunken" /> All that was tried
          </li>
        </ul>
      )}
      <ul className="mt-2 flex flex-col gap-4">
        {bars.map((bar) => (
          <li key={bar.id} className="text-sm">
            <p className="flex flex-wrap items-baseline gap-x-2">
              <span className="font-semibold">{bar.label}</span>
              {box && (
                <span className={bar.part ? "" : "text-muted"}>
                  {bar.text}
                  {bar.part && bar.unit && ` ${bar.unit}`}
                </span>
              )}
              <span className="tabular ml-auto text-muted">importance {formatPercent(bar.importance)}</span>
            </p>
            <span aria-hidden className="relative mt-1 block h-3.5 overflow-hidden rounded-[3px] border border-line-strong bg-sunken">
              {bar.part && (
                <span
                  className="absolute inset-y-0"
                  style={{ left: `${bar.part.from}%`, width: `${Math.max(0.75, bar.part.to - bar.part.from)}%`, background: theme.series[0] }}
                />
              )}
            </span>
            <span aria-hidden className="tabular flex justify-between text-xs text-muted">
              <span>{formatNumber(bar.min, 3)}</span>
              <span>{formatNumber(bar.max, 3)}</span>
            </span>
          </li>
        ))}
      </ul>
      <p className="mt-2 text-sm text-muted">Importance: how much a constant decides whether the outcome happens. All together make 100%.</p>
    </ChartCard>
  );
}

function Scatter({ result, box, labels }: { result: DiscoverResult; box: DiscoveryBox | undefined; labels: LabelLookup }) {
  const theme = CHART_THEMES[useThemeName()];
  const ids = Object.keys(result.samples.parameters);
  const [[x, y], setAxes] = useState<[string, string]>(() => {
    const [first = "", second = ""] = mainParameters(result, box);
    return [first, second];
  });
  const option = useMemo(() => {
    const axis = (id: string): ScatterAxis => {
      const { label, unit } = labels(id);
      const limit = box?.limits[id];
      return { id, label, title: unit ? `${label} (${unit})` : label, ...extentOf(result.samples.parameters[id] ?? []), limit: limit ?? null };
    };
    return y ? conditionsOption({ x: axis(x), y: axis(y), samples: result.samples }, theme) : null;
  }, [x, y, box, labels, result, theme]);
  if (!option) return null;
  const others = box ? Object.keys(box.limits).filter((id) => id !== x && id !== y) : [];
  const select = (label: string, value: string, other: string, set: (id: string) => void) => (
    <Field label={label}>
      <Select value={value} onChange={(event) => set(event.target.value)}>
        {ids
          .filter((id) => id !== other)
          .map((id) => (
            <option key={id} value={id}>
              {labels(id).label}
            </option>
          ))}
      </Select>
    </Field>
  );
  return (
    <ChartCard
      title={`${labels(y).label} against ${labels(x).label}`}
      unit={labels(y).unit}
      table={() => (
        <DataTable
          caption="The runs, at most 200"
          columns={[labels(x).label, labels(y).label, "Outcome", "Of interest"]}
          rows={result.samples.outcome
            .slice(0, 200)
            .map((value, index) => [
              formatNumber(result.samples.parameters[x]?.[index]),
              formatNumber(result.samples.parameters[y]?.[index]),
              formatNumber(value),
              result.samples.of_interest[index] ? "yes" : "no",
            ])}
        />
      )}
    >
      {ids.length > 2 && (
        <div className="mb-2 grid grid-cols-2 gap-3">
          {select("Across", x, y, (id) => setAxes([id, y]))}
          {select("Up", y, x, (id) => setAxes([x, id]))}
        </div>
      )}
      <ul className="flex flex-wrap gap-x-4 text-sm text-muted">
        <li className="flex items-center gap-2">
          <span aria-hidden className="size-2 rounded-full" style={{ background: theme.series[0] }} /> With the outcome
        </li>
        <li className="flex items-center gap-2">
          <span aria-hidden className="size-2 rounded-full border border-muted" /> Without it
        </li>
        {box && (box.limits[x] || box.limits[y]) && (
          <li className="flex items-center gap-2">
            <span aria-hidden className="size-3 border-[1.5px] border-ink" /> The conditions
          </li>
        )}
      </ul>
      <EChart option={option} className="h-80" label={`Runs by ${labels(x).label} and ${labels(y).label}, with and without the outcome`} />
      {others.length > 0 && (
        <p className="text-sm text-muted">
          The conditions also limit {others.map((id) => labels(id).label).join(", ")}, so not every point inside the frame meets them all.
        </p>
      )}
    </ChartCard>
  );
}

function Path({ result }: { result: DiscoverResult }) {
  const theme = CHART_THEMES[useThemeName()];
  const [first] = result.boxes;
  const option = useMemo(() => tradeoffPathOption(result.path, first!, theme), [result.path, first, theme]);
  return (
    <ChartCard
      title={`Simpler or surer${result.boxes.length > 1 ? ", first conditions" : ""}`}
      unit="density"
      table={() => (
        <DataTable
          caption="Coverage and density while limits are added"
          columns={["Limited constants", "Coverage", "Density"]}
          rows={result.path.map((item) => [String(item.restricted), formatPercent(item.coverage), formatPercent(item.density)])}
        />
      )}
    >
      <EChart option={option} className="h-64" label="Trade-off between coverage and density. The large point is the choice shown above." />
      <p className="text-sm text-muted">
        Stricter conditions are right more often (up) but miss more cases (left). The large point is the choice shown above.
      </p>
    </ChartCard>
  );
}
