import type { Band, DiscoverResult, Forecast, InformationResult, Tipping } from "@/lib/api";
import type { ChartTheme } from "@/lib/chart-theme";
import { timeCell, timeTitle, type Calendar } from "@/lib/dates";
import { formatNumber, formatPercent, plural } from "@/lib/format";
import type { SlottedOption, Stretch } from "@/lib/information";
import { balancesAt, cycleAt, POINT_KINDS, segmentsOf } from "@/lib/tipping";
import type { EChartsCoreOption } from "./echart";
import { base, fanOption, timeAxis, tooltip, valueAxis, type AxisPointerParam } from "./options";
import { tooltipBody } from "./tooltip";

const pointer = (theme: ChartTheme) => ({ type: "line", snap: false, lineStyle: { color: theme.muted, width: 1, type: "solid" } });
const line = { type: "line", showSymbol: false, silent: true, emphasis: { disabled: true } } as const;
const upright = (at: number, color: string, type: "solid" | "dashed", width = 1.5) => ({ xAxis: at, lineStyle: { color, type, width } });
const markLine = (data: object[]) => ({ precision: 14, silent: true, symbol: "none", animation: false, label: { show: false }, data });

/** A forecast with the measurements it knew (hollow circles) and those it did not (filled diamonds). */
export function forecastOption(
  input: { band: Band; points: Forecast["points"]; cutoff: number; times: readonly number[]; timeUnit: string; calendar: Calendar | null },
  theme: ChartTheme,
): EChartsCoreOption {
  const { band, points, cutoff, times, timeUnit, calendar } = input;
  const pairs = (seen: boolean) => points.filter((point) => point.seen === seen).map(({ time, value }) => [time, value]);
  const fan = fanOption(band, times, timeUnit, theme, points.map(({ time, value }) => [time, value]), calendar);
  const series = (fan.series as { id: string }[]).filter((item) => item.id !== "measured");
  return {
    ...fan,
    series: [
      ...series,
      {
        id: "known",
        type: "scatter",
        symbolSize: 7,
        silent: true,
        data: pairs(true),
        itemStyle: { color: theme.surface, borderColor: theme.muted, borderWidth: 1.5 },
        markLine: markLine([upright(cutoff, theme.ink, "dashed")]),
      },
      {
        id: "hidden",
        type: "scatter",
        symbol: "diamond",
        symbolSize: 11,
        silent: true,
        data: pairs(false),
        itemStyle: { color: theme.ink, borderColor: theme.surface, borderWidth: 1.5 },
      },
    ],
  };
}

export type ScatterAxis = { id: string; title: string; label: string; min: number; max: number; limit: { min: number | null; max: number | null } | null };

/** Runs by two constants. Colour, size and fill say whether the outcome happened; the box is drawn over them. */
export function conditionsOption(
  { x, y, samples }: { x: ScatterAxis; y: ScatterAxis; samples: DiscoverResult["samples"] },
  theme: ChartTheme,
): EChartsCoreOption {
  const [across, up] = [samples.parameters[x.id] ?? [], samples.parameters[y.id] ?? []];
  const pairs = (wanted: boolean) =>
    across.flatMap((value, index) => (samples.of_interest[index] === wanted ? [[value, up[index]!, samples.outcome[index] ?? null]] : []));
  const boxed = x.limit !== null || y.limit !== null;
  const corner = (side: "min" | "max") => ({ coord: [x.limit?.[side] ?? x[side], y.limit?.[side] ?? y[side]] });
  return {
    ...base(theme),
    xAxis: { ...valueAxis(theme, x.title, "x"), min: x.min, max: x.max },
    yAxis: { ...valueAxis(theme, "", "y"), min: y.min, max: y.max },
    tooltip: {
      ...tooltip(theme),
      trigger: "item",
      formatter: ({ seriesId, value }: { seriesId: string; value: [number, number, number | null] }) =>
        tooltipBody(seriesId === "yes" ? "With the outcome" : "Without the outcome", [
          { color: null, value: formatNumber(value[0]), name: x.label },
          { color: null, value: formatNumber(value[1]), name: y.label },
          { color: null, value: formatNumber(value[2]), name: "outcome" },
        ]),
    },
    series: [
      {
        id: "no",
        type: "scatter",
        symbolSize: 5,
        large: false,
        data: pairs(false),
        itemStyle: { color: "transparent", borderColor: theme.muted, borderWidth: 1, opacity: 0.55 },
        ...(boxed
          ? {
              markArea: {
                silent: true,
                animation: false,
                itemStyle: { color: theme.series[0], opacity: 0.12, borderColor: theme.ink, borderWidth: 1.5 },
                data: [[corner("min"), corner("max")]],
              },
            }
          : {}),
      },
      { id: "yes", type: "scatter", symbolSize: 7, data: pairs(true), itemStyle: { color: theme.series[0], borderColor: theme.surface, borderWidth: 0.75 } },
    ],
  };
}

/** Coverage against density while the box is made smaller. */
export function tradeoffPathOption(
  path: DiscoverResult["path"],
  chosen: { coverage: number; density: number },
  theme: ChartTheme,
): EChartsCoreOption {
  const percent = { min: 0, max: 1, interval: 0.25 };
  const label = { color: theme.muted, fontSize: 12, formatter: (value: number) => formatPercent(value) };
  const color = theme.series[0]!;
  const nearest = path.reduce(
    (best, item, index) => {
      const distance = Math.hypot(item.coverage - chosen.coverage, item.density - chosen.density);
      return distance < best.distance ? { index, distance } : best;
    },
    { index: -1, distance: Infinity },
  ).index;
  return {
    ...base(theme),
    xAxis: { ...valueAxis(theme, "Coverage", "x"), ...percent, axisLabel: label },
    yAxis: { ...valueAxis(theme, "", "y"), ...percent, axisLabel: label },
    tooltip: {
      ...tooltip(theme),
      trigger: "item",
      formatter: ({ dataIndex }: { dataIndex: number }) => {
        const item = path[dataIndex]!;
        return tooltipBody(item.restricted === 0 ? "No limits" : `Limits on ${plural(item.restricted, "constant")}`, [
          { color: null, value: formatPercent(item.coverage), name: "coverage" },
          { color: null, value: formatPercent(item.density), name: "density" },
        ]);
      },
    },
    series: [
      {
        type: "line",
        emphasis: { disabled: true },
        lineStyle: { color, width: 1.5, opacity: 0.6 },
        data: path.map(({ coverage, density }, index) => ({
          value: [coverage, density],
          symbol: "circle",
          symbolSize: index === nearest ? 16 : 7,
          itemStyle: { color, borderColor: index === nearest ? theme.ink : theme.surface, borderWidth: index === nearest ? 3 : 1 },
        })),
      },
    ],
  };
}

/** Expected objective of each option along one constant, with a mark where the best option changes. */
export function choiceOption(
  input: { curve: InformationResult["curves"][string]; options: readonly SlottedOption[]; stretches: readonly Stretch[]; axis: string; unit: string },
  theme: ChartTheme,
): EChartsCoreOption {
  const { curve, options, stretches, axis, unit } = input;
  const color = (option: SlottedOption) => theme.series[option.slot]!;
  return {
    ...base(theme),
    xAxis: { ...valueAxis(theme, axis, "x"), min: curve.x[0], max: curve.x.at(-1) },
    yAxis: { ...valueAxis(theme, "", "y"), scale: true },
    tooltip: {
      ...tooltip(theme),
      trigger: "axis",
      axisPointer: { ...pointer(theme), snap: true },
      formatter: (params: AxisPointerParam[]) => {
        const index = params[0]?.dataIndex ?? 0;
        const at = curve.x[index]!;
        const best = stretches.find((item) => at <= item.to)?.option;
        return tooltipBody(
          `${axis}: ${formatNumber(at)}`,
          options.map((option) => ({
            color: color(option),
            value: `${formatNumber(curve.options[option.name]?.[index])} ${unit}`.trim(),
            name: option.name === best ? `${option.title}, best` : option.title,
          })),
        );
      },
    },
    series: options.map((option, index) => ({
      ...line,
      id: option.name,
      data: curve.x.map((at, position) => [at, curve.options[option.name]?.[position] ?? null]),
      lineStyle: { width: 2, color: color(option), cap: "round", join: "round" },
      itemStyle: { color: color(option) },
      ...(index === 0 && stretches.length > 1
        ? { markLine: markLine(stretches.slice(1).map((item) => upright(item.from, theme.muted, "dashed"))) }
        : {}),
    })),
  };
}

const SYMBOL_SIZES = { fold: 13, hopf: 14, branch: 11 } as const;

/** States of balance of one stock along a constant: solid when stable, dashed when not, a band for cycles. */
export function bifurcationOption(
  input: { tipping: Tipping; stock: string; axis: string; label: string; present: number },
  theme: ChartTheme,
): EChartsCoreOption {
  const { tipping, stock, axis, label, present } = input;
  const color = theme.series[0]!;
  const { cycles } = tipping;
  const band = cycles
    ? cycles.parameter
        .map((at, index) => ({ at, low: cycles.low[stock]?.[index] ?? NaN, high: cycles.high[stock]?.[index] ?? NaN }))
        .filter(({ low, high }) => Number.isFinite(low) && Number.isFinite(high))
        .sort((a, b) => a.at - b.at)
    : [];
  const edge = { ...line, lineStyle: { color, width: 1.25, opacity: 0.8 } };
  return {
    ...base(theme),
    xAxis: { ...valueAxis(theme, axis, "x"), min: tipping.from, max: tipping.to },
    yAxis: { ...valueAxis(theme, "", "y"), scale: true },
    tooltip: {
      ...tooltip(theme),
      trigger: "axis",
      axisPointer: pointer(theme),
      formatter: (params: AxisPointerParam[]) => {
        const at = params[0]?.axisValue ?? tipping.from;
        const cycle = cycleAt(cycles, stock, at);
        return tooltipBody(`${axis}: ${formatNumber(at)}`, [
          ...balancesAt(tipping, stock, at).map(({ value, stability }) => ({ color, value: formatNumber(value), name: `${label}, ${stability}` })),
          ...(cycle ? [{ color: null, value: `${formatNumber(cycle.low)} to ${formatNumber(cycle.high)}`, name: "swings between" }] : []),
        ]);
      },
    },
    series: [
      ...(band.length > 1
        ? [
            { ...line, id: "cycle:base", stack: "cycle", stackStrategy: "all", data: band.map(({ at, low }) => [at, low]), lineStyle: { opacity: 0 } },
            {
              ...line,
              id: "cycle:band",
              stack: "cycle",
              stackStrategy: "all",
              data: band.map(({ at, low, high }) => [at, high - low]),
              lineStyle: { opacity: 0 },
              areaStyle: { color, opacity: 0.2 },
            },
            { ...edge, id: "cycle:low", data: band.map(({ at, low }) => [at, low]) },
            { ...edge, id: "cycle:high", data: band.map(({ at, high }) => [at, high]) },
          ]
        : []),
      ...tipping.branches.flatMap((branch, number) =>
        segmentsOf(branch, stock).map((segment, index) => ({
          ...line,
          id: `branch:${number}:${index}`,
          data: segment.points,
          lineStyle: { color, width: segment.line === "solid" ? 2.5 : 2, type: segment.line, cap: segment.line === "solid" ? "round" : "butt" },
          itemStyle: { color },
        })),
      ),
      {
        id: "points",
        type: "scatter",
        silent: true,
        z: 5,
        data: tipping.points.flatMap((point, index) => {
          const value = point.values[stock];
          if (value === undefined) return [];
          return {
            value: [point.parameter, value],
            symbol: POINT_KINDS[point.kind].symbol,
            symbolSize: SYMBOL_SIZES[point.kind],
            label: { show: true, formatter: String(index + 1), position: "top", distance: 6, color: theme.ink, fontSize: 13, fontWeight: 700 },
          };
        }),
        itemStyle: { color: theme.ink, borderColor: theme.surface, borderWidth: 1.5 },
        markLine: markLine(present >= tipping.from && present <= tipping.to ? [upright(present, theme.muted, "dashed", 1)] : []),
      },
    ],
  };
}

/** Imported measurements, joined by a thin line so that jumps and gaps catch the eye. */
export function measuredOption(
  { points, timeUnit, calendar }: { points: readonly [number, number][]; timeUnit: string; calendar: Calendar | null },
  theme: ChartTheme,
): EChartsCoreOption {
  const color = theme.series[0]!;
  const [first = 0, last = 1] = [points[0]?.[0], points.at(-1)?.[0]];
  const room = (last - first) * 0.02 || 1;
  return {
    ...base(theme),
    xAxis: timeAxis(theme, [first - room, last + room], timeUnit, calendar),
    yAxis: { ...valueAxis(theme, "", "y"), scale: true },
    tooltip: {
      ...tooltip(theme),
      trigger: "axis",
      axisPointer: pointer(theme),
      formatter: (params: AxisPointerParam[]) => {
        const [at, value] = points[params[0]?.dataIndex ?? 0]!;
        return tooltipBody(calendar ? timeCell(at, calendar) : timeTitle(at, timeUnit, null), [{ color, value: formatNumber(value), name: "measured" }]);
      },
    },
    series: [
      {
        type: "line",
        data: points as [number, number][],
        symbol: "circle",
        symbolSize: points.length > 150 ? 3 : 7,
        showSymbol: true,
        showAllSymbol: true,
        emphasis: { disabled: true },
        lineStyle: { color, width: 1, opacity: 0.45 },
        itemStyle: { color, borderColor: theme.surface, borderWidth: points.length > 150 ? 0 : 1 },
      },
    ],
  };
}
