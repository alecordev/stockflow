"use client";

import { useMemo } from "react";
import type { InformationResult } from "@/lib/api";
import { CHART_THEMES, type ChartTheme } from "@/lib/chart-theme";
import { formatNumber, formatPercent, plural } from "@/lib/format";
import { useThemeName } from "@/lib/hooks";
import { bestAlong, drawnOptions, switchText, worthRows, type SlottedOption } from "@/lib/information";
import { createLabelLookup, humanize, type LabelLookup } from "@/lib/names";
import { objectiveName } from "@/lib/policy";
import { choiceOption } from "../charts/analysis-options";
import { ChartCard, DataTable } from "../charts/chart-card";
import { EChart } from "../charts/echart";
import { Notice } from "../ui/feedback";

/** Which option to choose now, and what it would be worth to know more first. */
export function InformationView({ result }: { result: InformationResult }) {
  const theme = CHART_THEMES[useThemeName()];
  const labels = useMemo(() => createLabelLookup(result.variables), [result.variables]);
  const { objective, options, perfect } = result;
  const drawn = useMemo(() => drawnOptions(result), [result]);
  const chosen = options.find((option) => option.name === result.chosen);
  const goal = objectiveName(objective, (id) => labels(id).label);
  const amount = (value: number) => `${formatNumber(value, 3)}${objective.unit ? ` ${objective.unit}` : ""}`;
  // Rounding leaves tiny values where nothing is to be gained.
  const spread = Math.max(...options.map((option) => Math.abs(option.p95 - option.p05)), 0);
  const nothing = perfect <= spread * 1e-6;
  const curves = Object.entries(result.curves).sort(([a], [b]) => (result.parameters[b]?.value ?? 0) - (result.parameters[a]?.value ?? 0));
  return (
    <>
      <div className="grid gap-4 md:grid-cols-2">
        <section aria-labelledby="choice" className="rounded-lg border border-line bg-panel p-4">
          <h2 id="choice" className="text-sm font-normal text-muted">
            Best choice with what is known now
          </h2>
          <p className="mt-1 text-2xl font-bold wrap-anywhere">{chosen?.title ?? humanize(result.chosen)}</p>
          {chosen && (
            <p className="mt-2 text-sm">
              It has the {objective.goal === "maximize" ? "highest" : "lowest"} expected {goal}, {amount(chosen.mean)}, and is the best option in{" "}
              {formatPercent(chosen.best_share)} of the futures.
            </p>
          )}
        </section>
        <section aria-labelledby="perfect" className="rounded-lg border border-line bg-panel p-4">
          <h2 id="perfect" className="text-sm font-normal text-muted">
            Worth of knowing everything before choosing
          </h2>
          <p className="mt-1 text-2xl font-bold wrap-anywhere">{nothing ? "Nothing" : amount(perfect)}</p>
          <p className="mt-2 text-sm">
            {nothing
              ? "The same option is best in every future, so no study would change the choice."
              : `The gain in expected ${goal} if every unknown were known. No study can be worth more than this.`}
          </p>
        </section>
      </div>
      {result.failed_runs > 0 && (
        <Notice tone="warn">{plural(result.failed_runs, "run")} failed and are left out of the figures below.</Notice>
      )}
      <div className="grid grid-cols-[minmax(0,1fr)] items-start gap-4 lg:grid-cols-2">
        <Worth result={result} labels={labels} theme={theme} amount={amount} />
        <Options result={result} drawn={drawn} theme={theme} goal={goal} />
      </div>
      {curves.length > 0 && (
        <section aria-labelledby="curves" className="flex flex-col gap-3">
          <h2 id="curves">Where the best option changes</h2>
          <p className="max-w-[75ch] text-sm text-muted">
            Expected {goal} of each option if one constant were known, averaged over all others. A dashed line marks where another option
            becomes the best.
          </p>
          {drawn.length < options.length && (
            <p className="text-sm text-muted">Only the {drawn.length} best options are drawn.</p>
          )}
          <div className="grid grid-cols-[minmax(0,1fr)] gap-4 lg:grid-cols-2">
            {curves.map(([id, curve]) => (
              <CurveChart key={id} {...labels(id)} curve={curve} result={result} drawn={drawn} theme={theme} />
            ))}
          </div>
        </section>
      )}
    </>
  );
}

function Worth({
  result,
  labels,
  theme,
  amount,
}: {
  result: InformationResult;
  labels: LabelLookup;
  theme: ChartTheme;
  amount: (value: number) => string;
}) {
  const { rows, scale } = useMemo(() => worthRows(result.parameters), [result.parameters]);
  const at = (value: number) => Math.min(100, Math.max(0, (value / scale) * 100));
  return (
    <ChartCard
      title="Worth of knowing one constant"
      unit={result.objective.unit}
      table={() => (
        <DataTable
          caption="Value of knowing each constant, with 95% intervals"
          columns={["Constant", "Worth", "95% interval", "Share of everything"]}
          rows={rows.map((row) => [
            labels(row.id).label,
            formatNumber(row.value, 3),
            `${formatNumber(row.low, 3)} to ${formatNumber(row.high, 3)}`,
            formatPercent(row.share),
          ])}
        />
      )}
    >
      <p className="flex items-center gap-2 text-sm text-muted">
        <span aria-hidden className="h-0.5 w-4 bg-ink" /> 95% interval
      </p>
      <ul className="mt-2 flex flex-col gap-4">
        {rows.map((row) => (
          <li key={row.id} className="text-sm" title={`95% interval ${formatNumber(row.low, 3)} to ${formatNumber(row.high, 3)}`}>
            <p className="flex flex-wrap items-baseline gap-x-2">
              <span className="font-semibold">{labels(row.id).label}</span>
              <span className="tabular">{amount(Math.max(0, row.value))}</span>
              <span className="tabular ml-auto text-muted">{formatPercent(row.share)} of everything</span>
            </p>
            <span aria-hidden className="relative mt-1 block h-3.5 rounded-[3px] bg-sunken">
              <span className="absolute inset-y-0 left-0 rounded-r-[4px]" style={{ width: `${at(row.value)}%`, background: theme.series[0] }} />
              <span className="absolute top-1/2 h-0.5 -translate-y-1/2 bg-ink" style={{ left: `${at(row.low)}%`, width: `${at(row.high) - at(row.low)}%` }} />
            </span>
            {row.worthless && <p className="mt-1 text-muted">May be worth nothing: more futures would tell.</p>}
          </li>
        ))}
      </ul>
      <p className="mt-2 text-sm text-muted">Compare this with what a study would cost. The parts need not add up to the whole.</p>
    </ChartCard>
  );
}

function Options({
  result,
  drawn,
  theme,
  goal,
}: {
  result: InformationResult;
  drawn: readonly SlottedOption[];
  theme: ChartTheme;
  goal: string;
}) {
  const slots = new Map(drawn.map((option) => [option.name, option.slot]));
  return (
    <ChartCard
      title="How often each option is best"
      unit="share of the futures"
      table={() => (
        <DataTable
          caption={`Options by ${goal}`}
          columns={["Option", "Expected", "5% to 95%", "Best in"]}
          rows={result.options.map((option) => [
            option.title,
            formatNumber(option.mean),
            `${formatNumber(option.p05)} to ${formatNumber(option.p95)}`,
            formatPercent(option.best_share),
          ])}
        />
      )}
    >
      <ul className="flex flex-col gap-4">
        {result.options.map((option) => {
          const slot = slots.get(option.name);
          return (
            <li key={option.name} className="text-sm">
              <p className="flex flex-wrap items-baseline gap-x-2">
                <span className="font-semibold">{option.title}</span>
                {option.name === result.chosen && <span className="text-good">best on average</span>}
                <span className="tabular ml-auto font-semibold">{formatPercent(option.best_share)}</span>
              </p>
              <span aria-hidden className="relative mt-1 block h-3.5 rounded-[3px] bg-sunken">
                <span
                  className="absolute inset-y-0 left-0 rounded-r-[4px]"
                  style={{ width: `${option.best_share * 100}%`, background: slot === undefined ? theme.axis : theme.series[slot] }}
                />
              </span>
              <p className="tabular mt-1 text-muted">
                Expected {formatNumber(option.mean)} {result.objective.unit}, 90% between {formatNumber(option.p05)} and {formatNumber(option.p95)}
              </p>
            </li>
          );
        })}
      </ul>
    </ChartCard>
  );
}

function CurveChart({
  label,
  unit,
  curve,
  result,
  drawn,
  theme,
}: {
  label: string;
  unit: string;
  curve: InformationResult["curves"][string];
  result: InformationResult;
  drawn: readonly SlottedOption[];
  theme: ChartTheme;
}) {
  const stretches = useMemo(() => bestAlong(curve, result.objective.goal), [curve, result.objective.goal]);
  const axis = unit ? `${label} (${unit})` : label;
  const option = useMemo(
    () => choiceOption({ curve, options: drawn, stretches, axis, unit: result.objective.unit }, theme),
    [curve, drawn, stretches, axis, result.objective.unit, theme],
  );
  const title = (name: string) => result.options.find((item) => item.name === name)?.title ?? name;
  const story = switchText(stretches, title, unit);
  return (
    <ChartCard
      title={label}
      unit={result.objective.unit}
      table={() => (
        <DataTable
          caption={`Expected objective by ${label}`}
          columns={[axis, ...drawn.map((item) => item.title)]}
          rows={curve.x.map((at, index) => [formatNumber(at), ...drawn.map((item) => formatNumber(curve.options[item.name]?.[index]))])}
        />
      )}
    >
      <ul className="flex flex-wrap gap-x-4 text-sm text-muted">
        {drawn.map((item) => (
          <li key={item.name} className="flex items-center gap-2">
            <span aria-hidden className="h-[3px] w-4 rounded-full" style={{ background: theme.series[item.slot] }} /> {item.title}
          </li>
        ))}
      </ul>
      <EChart option={option} className="h-64" label={`Expected objective of each option by ${label}. ${story}`} />
      <p className="text-sm">{story}</p>
    </ChartCard>
  );
}
