"use client";

import { CircleAlert, CircleCheck, Info, TriangleAlert } from "lucide-react";
import { useMemo } from "react";
import type { Forecast, ForecastCheck, ForecastResult, Score } from "@/lib/api";
import { CHART_THEMES, type ChartTheme } from "@/lib/chart-theme";
import { timeCell, timeHeading, timeText } from "@/lib/dates";
import { bandCalibre, biasText, coverageText, forecastVerdict, skillText, type Verdict } from "@/lib/forecast";
import { formatNumber, formatPercent, plural } from "@/lib/format";
import { useThemeName } from "@/lib/hooks";
import { createLabelLookup, humanize, type LabelLookup } from "@/lib/names";
import { locate } from "@/lib/playback";
import { forecastOption } from "../charts/analysis-options";
import { useCalendar } from "../charts/calendar";
import { ChartCard, DataTable, sampleRows } from "../charts/chart-card";
import { EChart } from "../charts/echart";
import { Notice } from "../ui/feedback";

const TONES: Record<Verdict["tone"], { Icon: typeof Info; tone: string }> = {
  good: { Icon: CircleCheck, tone: "text-good" },
  warn: { Icon: TriangleAlert, tone: "text-warn" },
  bad: { Icon: CircleAlert, tone: "text-bad" },
  info: { Icon: Info, tone: "text-water" },
};

/** Whether the model would have predicted its data: a verdict, the scores, and every check as a chart. */
export function ForecastView({ result }: { result: ForecastResult }) {
  const labels = useMemo(() => createLabelLookup(result.variables), [result.variables]);
  const verdict = forecastVerdict(result, (id) => labels(id).label);
  const { Icon, tone } = TONES[verdict.tone];
  return (
    <>
      <section aria-labelledby="verdict" className="flex max-w-[75ch] flex-col gap-1.5">
        <h2 id="verdict" className={`flex items-center gap-2.5 text-xl ${tone}`}>
          <Icon aria-hidden className="size-6 shrink-0" /> {verdict.title}
        </h2>
        <p>{verdict.text}</p>
        <p className="text-sm text-muted">
          Each check estimated the constants of “{humanize(result.calibration)}” from the data up to a cutoff, and predicted the rest
          without seeing it.
        </p>
      </section>
      {result.warnings.map((text) => (
        <Notice key={text} tone="warn">
          {text}
        </Notice>
      ))}
      {result.scores.length > 0 && <Scores result={result} labels={labels} />}
      {result.checks.map((check, index) => (
        <Check key={`${check.from}:${index}`} check={check} number={index + 1} result={result} labels={labels} />
      ))}
    </>
  );
}

const CALIBRES = { narrow: "Too narrow: too sure of itself", wide: "Wider than needed", fits: "About as wide as they should be" } as const;

function Scores({ result, labels }: { result: ForecastResult; labels: LabelLookup }) {
  return (
    <section aria-labelledby="scores" className="flex flex-col gap-3">
      <h2 id="scores">How good the forecasts were</h2>
      <ul className="grid grid-cols-[minmax(0,1fr)] gap-4 lg:grid-cols-2">
        {result.scores.map(({ variable, data, score }) => {
          const { label, unit } = labels(variable);
          const rows: { name: string; value: string; note: string }[] = [
            {
              name: "Typical error",
              value: `${formatNumber(score.rmse, 3)} ${unit}`.trim(),
              note: skillText(score.skill),
            },
            { name: "Leaning", value: "", note: biasText(score.bias, unit) },
            {
              name: "Width of the bands",
              value: "",
              note: `${coverageText(90, score.coverage_90)}, ${coverageText(50, score.coverage_50)}. ${score.points < 5 ? "Too few to tell whether they are right" : CALIBRES[bandCalibre(score)]}.`,
            },
          ];
          return (
            <li key={`${variable}:${data}`} className="flex min-w-0 flex-col gap-3 rounded-lg border border-line bg-panel p-4">
              <h3>
                {label} <span className="font-normal text-muted">{plural(score.points, "hidden point")}, all checks</span>
              </h3>
              <dl className="flex flex-col divide-y divide-line text-sm">
                {rows.map((row) => (
                  <div key={row.name} className="grid gap-x-4 py-2 sm:grid-cols-[9rem_minmax(0,1fr)]">
                    <dt className="text-muted">{row.name}</dt>
                    <dd>
                      {row.value && <span className="tabular mr-2 font-semibold">{row.value}</span>}
                      {row.note}
                    </dd>
                  </div>
                ))}
              </dl>
            </li>
          );
        })}
      </ul>
      <details className="rounded-lg border border-line bg-panel p-4">
        <summary className="font-semibold">All scores</summary>
        <div className="mt-3">
          <ScoreTable result={result} labels={labels} />
        </div>
      </details>
    </section>
  );
}

function ScoreTable({ result, labels }: { result: ForecastResult; labels: LabelLookup }) {
  const calendar = useCalendar();
  const { unit } = result.time;
  const row = (name: string, variable: string, score: Score) => [
    `${labels(variable).label}, ${name}`,
    String(score.points),
    formatNumber(score.rmse, 3),
    formatNumber(score.naive_rmse, 3),
    score.skill !== null ? `${formatNumber(score.skill * 100, 2)}%` : "–",
    formatNumber(score.mae, 3),
    formatNumber(score.bias, 3),
    formatNumber(score.crps, 3),
    formatPercent(score.coverage_50),
    formatPercent(score.coverage_90),
  ];
  return (
    <>
      <DataTable
        caption="Scores of the forecasts"
        columns={["Forecast", "Points", "RMSE", "RMSE, no change", "Better by", "Mean error size", "Bias", "CRPS", "In 50% band", "In 90% band"]}
        rows={[
          ...result.scores.map(({ variable, score }) => row("all checks", variable, score)),
          ...result.checks.flatMap((check) =>
            check.forecasts.flatMap(({ variable, score }) => (score ? [row(`from ${timeText(check.from, unit, calendar)}`, variable, score)] : [])),
          ),
        ]}
      />
      <p className="mt-3 max-w-[75ch] text-sm text-muted">
        RMSE is the typical size of an error, in the unit of the variable; “no change” is the error of repeating the last known
        measurement. Bias is positive when the forecast is too high. CRPS judges the whole band: smaller is better. Good 50% and 90%
        bands hold about half and nine tenths of the points.
      </p>
    </>
  );
}

function Check({ check, number, result, labels }: { check: ForecastCheck; number: number; result: ForecastResult; labels: LabelLookup }) {
  const theme = CHART_THEMES[useThemeName()];
  const calendar = useCalendar();
  const { unit } = result.time;
  const parameters = Object.entries(check.parameters);
  return (
    <section aria-labelledby={`check-${number}`} className="flex flex-col gap-3">
      <h2 id={`check-${number}`}>
        Data up to {timeText(check.from, unit, calendar)}, predicted to {timeText(check.to, unit, calendar)}
      </h2>
      {!check.converged && (
        <Notice tone="warn">The calibration of this check did not settle, so its bands are not reliable. Give the calibration more samples.</Notice>
      )}
      <div className="grid grid-cols-[minmax(0,1fr)] gap-4 lg:grid-cols-2">
        {check.forecasts.map((forecast) => (
          <ForecastChart
            key={`${forecast.variable}:${forecast.data}`}
            forecast={forecast}
            cutoff={check.from}
            time={result.time}
            {...labels(forecast.variable)}
            theme={theme}
          />
        ))}
      </div>
      {parameters.length > 0 && (
        <details className="rounded-lg border border-line bg-panel p-4">
          <summary className="font-semibold">Constants estimated from these data</summary>
          <div className="mt-3">
            <DataTable
              caption="Estimated constants of this check"
              columns={["Constant", "5%", "Median", "95%"]}
              rows={parameters.map(([id, { p05, p50, p95 }]) => {
                const { label, unit: own } = labels(id);
                return [own ? `${label} (${own})` : label, formatNumber(p05), formatNumber(p50), formatNumber(p95)];
              })}
            />
          </div>
        </details>
      )}
    </section>
  );
}

function ForecastChart({
  forecast,
  cutoff,
  time,
  label,
  unit,
  theme,
}: {
  forecast: Forecast;
  cutoff: number;
  time: ForecastResult["time"];
  label: string;
  unit: string;
  theme: ChartTheme;
}) {
  const calendar = useCalendar();
  const { bands: band, points, score } = forecast;
  const option = useMemo(
    () => forecastOption({ band, points, cutoff, times: time.values, timeUnit: time.unit, calendar }, theme),
    [band, points, cutoff, time, calendar, theme],
  );
  const hidden = points.filter((point) => !point.seen);
  const color = theme.series[0];
  return (
    <ChartCard
      title={label}
      unit={unit}
      table={() => (
        <>
          <DataTable
            caption={`Measurements and forecast of ${label}`}
            columns={[timeHeading(time.unit, calendar), "Measured", "Used", "5%", "Median", "95%"]}
            rows={points.map((point) => {
              const { index } = locate(time.values, point.time);
              return [
                timeCell(point.time, calendar),
                formatNumber(point.value),
                point.seen ? "yes" : "no",
                ...[band.p05, band.p50, band.p95].map((values) => formatNumber(values[index])),
              ];
            })}
          />
          {points.length === 0 && (
            <DataTable
              caption={`Forecast of ${label}`}
              columns={[timeHeading(time.unit, calendar), "5%", "Median", "95%"]}
              rows={sampleRows(time.values.length).map((row) => [
                timeCell(time.values[row], calendar),
                ...[band.p05, band.p50, band.p95].map((values) => formatNumber(values[row])),
              ])}
            />
          )}
        </>
      )}
    >
      <ul className="flex flex-wrap gap-x-4 gap-y-1 text-sm text-muted">
        <li className="flex items-center gap-2">
          <span aria-hidden className="h-[3px] w-4 rounded-full" style={{ background: color }} /> Median
        </li>
        <li className="flex items-center gap-2">
          <span aria-hidden className="size-3 rounded-[3px]" style={{ background: color, opacity: 0.45 }} /> 50% band
        </li>
        <li className="flex items-center gap-2">
          <span aria-hidden className="size-3 rounded-[3px]" style={{ background: color, opacity: 0.2 }} /> 90% band
        </li>
        <li className="flex items-center gap-2">
          <span aria-hidden className="size-2 rounded-full border-[1.5px] border-muted" /> Used
        </li>
        <li className="flex items-center gap-2">
          <span aria-hidden className="size-2 rotate-45 bg-ink" /> Hidden from the model
        </li>
        <li className="flex items-center gap-2">
          <span aria-hidden className="h-4 border-l-2 border-dashed border-ink" /> Cutoff
        </li>
      </ul>
      <EChart
        option={option}
        className="h-72"
        label={`Forecast of ${label} from ${timeText(cutoff, time.unit, calendar)}, with ${plural(hidden.length, "measurement")} that the model did not see`}
      />
      <p className="text-sm text-muted">
        {score ? `${skillText(score.skill)}. ${coverageText(90, score.coverage_90)} (${score.points}).` : "No measurement after the cutoff, so nothing to score."}
      </p>
    </ChartCard>
  );
}
