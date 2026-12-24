"use client";

import { useMemo } from "react";
import type { CalibrateResult, PosteriorSummary, Run } from "@/lib/api";
import { CHART_THEMES, type ChartTheme } from "@/lib/chart-theme";
import { formatNumber, formatPercent } from "@/lib/format";
import { useThemeName } from "@/lib/hooks";
import { createLabelLookup, type LabelLookup } from "@/lib/names";
import type { PlaybackClock } from "@/lib/playback";
import { histogram } from "@/lib/stats";
import { BandChart } from "../charts/band-chart";
import { ChartCard, DataTable } from "../charts/chart-card";
import { EChart } from "../charts/echart";
import { posteriorOption } from "../charts/options";
import { Notice } from "../ui/feedback";
import { UseValues } from "./use-values";

/** Estimated constants with their uncertainty, and how well the model then agrees with the data. */
export function CalibrationSummary({ run, result, clock }: { run: Run; result: CalibrateResult; clock: PlaybackClock }) {
  const theme = CHART_THEMES[useThemeName()];
  const labels = useMemo(() => createLabelLookup(result.variables), [result.variables]);
  const parameters = Object.entries(result.parameters);
  const best = Object.fromEntries(parameters.map(([id, summary]) => [id, summary.best]));
  return (
    <>
      {!result.converged && <NotConverged parameters={result.parameters} labels={labels} />}
      <section aria-labelledby="estimates" className="flex flex-col gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <h2 id="estimates" className="mr-auto">
            Estimated constants
          </h2>
          <UseValues run={run} values={best} name="Best fit" />
        </div>
        <p className="max-w-[75ch] text-sm text-muted">
          Each chart shows which values agree with the measurements: the higher, the more likely. {result.evaluations.toLocaleString("en-US")}{" "}
          simulations, {formatPercent(result.acceptance)} of the steps accepted.
        </p>
        <div className="grid grid-cols-[minmax(0,1fr)] gap-4 md:grid-cols-2 2xl:grid-cols-3">
          {parameters.map(([id, summary]) => (
            <Posterior key={id} samples={result.samples[id] ?? []} summary={summary} {...labels(id)} theme={theme} />
          ))}
        </div>
      </section>
      <section aria-label="Agreement with the data" className="grid grid-cols-[minmax(0,1fr)] gap-4 lg:grid-cols-2">
        {result.observations.map(({ variable, data, points }) => {
          const band = result.bands[variable];
          if (!band) return null;
          const { label, unit } = labels(variable);
          return (
            <BandChart
              key={`${variable}:${data}`}
              title={`${label} and the measurements`}
              of="the estimates"
              band={band}
              time={result.time}
              points={points}
              label={label}
              unit={unit}
              clock={clock}
              theme={theme}
            />
          );
        })}
      </section>
    </>
  );
}

function NotConverged({ parameters, labels }: { parameters: Record<string, PosteriorSummary>; labels: LabelLookup }) {
  const doubtful = Object.entries(parameters).filter(([, { rhat, ess }]) => rhat >= 1.05 || ess <= 200);
  const names = doubtful.map(([id]) => labels(id).label).join(", ");
  return (
    <Notice tone="warn">
      <p className="font-semibold">Do not trust these estimates yet</p>
      <p>
        The search did not settle{names && ` for ${names}`}: parts of it still disagree, or it holds too few independent samples. Run
        the calibration again with more samples. If that does not help, the data may not be enough to tell these constants apart.
      </p>
    </Notice>
  );
}

function Posterior({
  samples,
  summary,
  label,
  unit,
  theme,
}: {
  samples: number[];
  summary: PosteriorSummary;
  label: string;
  unit: string;
  theme: ChartTheme;
}) {
  const bins = useMemo(() => histogram(samples, 30), [samples]);
  const option = useMemo(() => {
    const markers = [
      { value: summary.before, name: "Before", strong: false },
      { value: summary.best, name: "Best", strong: true },
    ];
    return posteriorOption(bins, markers, unit, theme);
  }, [bins, summary, unit, theme]);
  return (
    <ChartCard
      title={label}
      unit={unit}
      table={() => (
        <DataTable
          caption={`Estimate of ${label}`}
          columns={["Figure", "Value"]}
          rows={[
            ["Best", formatNumber(summary.best)],
            ["Before", formatNumber(summary.before)],
            ["Mean", formatNumber(summary.mean)],
            ["Standard deviation", formatNumber(summary.sd)],
            ["5% to 95%", `${formatNumber(summary.p05)} to ${formatNumber(summary.p95)}`],
            ["Median", formatNumber(summary.p50)],
            ["Agreement of the chains (R-hat)", formatNumber(summary.rhat, 3)],
            ["Independent samples", formatNumber(summary.ess, 3)],
          ]}
        />
      )}
    >
      <ul className="flex flex-wrap gap-x-4 text-sm">
        <li className="flex items-center gap-2">
          <span aria-hidden className="h-4 border-l-2 border-ink" />
          <span className="text-muted">Best</span> <span className="tabular font-semibold">{formatNumber(summary.best)}</span>
        </li>
        <li className="flex items-center gap-2">
          <span aria-hidden className="h-4 border-l-2 border-dashed border-muted" />
          <span className="text-muted">Before</span> <span className="tabular font-semibold">{formatNumber(summary.before)}</span>
        </li>
      </ul>
      <EChart
        option={option}
        className="h-44"
        label={`Likely values of ${label}: 90% between ${formatNumber(summary.p05)} and ${formatNumber(summary.p95)}`}
      />
      <p className="text-sm text-muted">
        90% likely between {formatNumber(summary.p05)} and {formatNumber(summary.p95)}
      </p>
    </ChartCard>
  );
}
