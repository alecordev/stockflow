import type { Band, Series } from "@/lib/api";
import type { ChartTheme } from "@/lib/chart-theme";
import { dateTicks, timeTitle, type Calendar } from "@/lib/dates";
import type { LoopSeries } from "@/lib/dominance";
import { formatCompact, formatNumber, formatPercent } from "@/lib/format";
import { locate, sample } from "@/lib/playback";
import type { Span } from "@/lib/rules";
import type { Bin } from "@/lib/stats";
import type { Panel, PanelSeries } from "@/lib/panels";
import type { EChartsCoreOption } from "./echart";
import { tooltipBody } from "./tooltip";

/** Fixed margins, so that the playback veil can line up with the plot without asking ECharts. */
export const PLOT = { left: 58, right: 18, top: 14, bottom: 42 };

const FONT = "var(--font-archivo), system-ui, sans-serif";

/** ECharts moves mark lines to two decimals by default, which puts a constant of 0.026 at 0.03. */
const MARK_PRECISION = 14;

export type AxisPointerParam = { axisValue?: number; dataIndex: number };

function fontFamily(): string {
  if (typeof document === "undefined") return "sans-serif";
  return getComputedStyle(document.documentElement).getPropertyValue("--font-archivo") || "sans-serif";
}

export function base(theme: ChartTheme): EChartsCoreOption {
  return {
    animation: false,
    textStyle: { fontFamily: fontFamily(), color: theme.muted },
    grid: { ...PLOT, outerBoundsMode: "none" },
  };
}

const moving = (duration: number) =>
  duration > 0 ? { animation: true, animationDuration: 0, animationDurationUpdate: duration, animationEasingUpdate: "cubicOut" as const } : {};

export function tooltip(theme: ChartTheme) {
  return {
    backgroundColor: theme.surface,
    borderColor: theme.axis,
    borderWidth: 1,
    padding: [8, 10],
    textStyle: { color: theme.ink, fontSize: 13, fontFamily: FONT },
    confine: true,
    transitionDuration: 0,
  };
}

export function valueAxis(theme: ChartTheme, name: string, along: "x" | "y") {
  return {
    type: "value" as const,
    name: along === "x" ? name : "",
    nameLocation: "middle" as const,
    nameGap: 26,
    nameTextStyle: { color: theme.muted, fontSize: 12 },
    axisLine: { show: along === "x", onZero: false, lineStyle: { color: theme.axis } },
    axisTick: { show: false },
    axisLabel: { color: theme.muted, fontSize: 12, hideOverlap: true, formatter: (value: number) => formatCompact(value) },
    splitLine: { show: along === "y", lineStyle: { color: theme.grid } },
    splitNumber: along === "x" ? 6 : 4,
  };
}

export function timeAxis(theme: ChartTheme, times: readonly number[], unit: string, calendar: Calendar | null) {
  const [min, max] = [times[0], times.at(-1)];
  const axis = { ...valueAxis(theme, calendar ? "Date" : unit ? `Time (${unit})` : "Time", "x"), min, max };
  if (!calendar || min === undefined || max === undefined) return axis;
  const labelsBetween = (from: number, to: number) => dateLabels(calendar, from, to);
  return { ...axis, labelsBetween, axisLabel: { ...axis.axisLabel, ...labelsBetween(min, max) } };
}

/** The axis counts in numbers; its labels stand at round moments of the calendar. */
function dateLabels(calendar: Calendar, from: number, to: number) {
  const ticks = dateTicks(calendar, from, to);
  const nearest = (value: number) =>
    ticks.reduce((best, tick) => (Math.abs(tick.time - value) < Math.abs(best.time - value) ? tick : best), ticks[0]!);
  return { customValues: ticks.map((tick) => tick.time), formatter: (value: number) => (ticks.length > 0 ? nearest(value).label : "") };
}

export const zoom = [{ type: "inside", xAxisIndex: 0, zoomOnMouseWheel: "ctrl", moveOnMouseMove: false, filterMode: "none" }];

export function colorOf(theme: ChartTheme, series: Pick<PanelSeries, "slot">): string {
  return theme.series[series.slot % theme.series.length]!;
}

export type TimePanelInput = {
  panel: Panel;
  hidden: ReadonlySet<string>;
  times: readonly number[];
  timeUnit: string;
  calendar?: Calendar | null;
  theme: ChartTheme;
  /** Curves drawn faintly behind the panel's own, matched by the key of the series. */
  ghosts?: { times: readonly number[]; series: readonly PanelSeries[] } | null;
  /** Milliseconds of the transition to new values; 0 switches it off. */
  transition?: number;
  /** Ends of the time axis, when it should show more than the data. */
  window?: { from: number; to: number };
  /** Extra marks, such as the times of decisions. */
  marks?: readonly number[];
  /** Times in which rules were active, drawn as shaded areas behind the curves. */
  spans?: readonly Span[];
};

/** Neutral areas, because colour belongs to the curves. A name stands on the longest area of its rule. */
function spanSeries(spans: readonly Span[], theme: ChartTheme) {
  const names = [...new Set(spans.map((span) => span.name))];
  const longest = new Map<string, Span>();
  for (const span of spans) {
    const known = longest.get(span.name);
    if (!known || span.to - span.from > known.to - known.from) longest.set(span.name, span);
  }
  return {
    id: "spans",
    type: "line",
    data: [],
    silent: true,
    markArea: {
      silent: true,
      itemStyle: { color: theme.muted, opacity: 0.13 },
      data: spans.map((span) => [
        {
          xAxis: span.from,
          name: longest.get(span.name) === span ? span.name : "",
          label: { position: "insideTop", distance: 3 + names.indexOf(span.name) * 14, color: theme.muted, fontSize: 11 },
        },
        { xAxis: span.to },
      ]),
    },
  };
}

/** Series of an earlier result, in the same colour but thin and faint. */
function ghostSeries(ghosts: NonNullable<TimePanelInput["ghosts"]>, hidden: ReadonlySet<string>, theme: ChartTheme) {
  return ghosts.series
    .filter((series) => !hidden.has(series.key))
    .map((series) => ({
      id: `ghost:${series.key}`,
      type: "line",
      data: series.x ? phasePoints(series) : ghosts.times.map((time, index) => [time, series.values[index] ?? null]),
      showSymbol: false,
      silent: true,
      z: 1,
      emphasis: { disabled: true },
      animation: false,
      lineStyle: { width: 1.5, color: colorOf(theme, series), opacity: 0.35 },
    }));
}

export function timeOption(input: TimePanelInput): EChartsCoreOption {
  const { panel, hidden, times, timeUnit, calendar = null, theme, ghosts, transition = 0, window, marks = [], spans = [] } = input;
  const shown = panel.series.filter((series) => !hidden.has(series.key));
  const stacked = panel.kind === "stacked";
  return {
    ...base(theme),
    ...moving(transition),
    dataZoom: zoom,
    xAxis: timeAxis(theme, window ? [window.from, window.to] : times, timeUnit, calendar),
    yAxis: { ...valueAxis(theme, "", "y"), scale: panel.kind === "line" },
    tooltip: {
      ...tooltip(theme),
      trigger: "axis",
      axisPointer: { type: "line", lineStyle: { color: theme.muted, width: 1, type: "solid" } },
      formatter: (params: AxisPointerParam[]) => {
        const index = params[0]?.dataIndex ?? 0;
        const rows = shown.map((series) => ({
          color: colorOf(theme, series),
          value: formatNumber(series.values[index]),
          name: series.name,
        }));
        const time = times[index] ?? NaN;
        const active = new Set(spans.filter((span) => span.from <= time && time < span.to).map((span) => span.name));
        const states = [...active].map((name) => ({ color: null, value: "active", name }));
        return tooltipBody(timeTitle(times[index], timeUnit, calendar), [...(stacked ? rows.reverse() : rows), ...states]);
      },
    },
    series: [
      ...(spans.length > 0 ? [spanSeries(spans, theme)] : []),
      ...shown.map((series) => ({
        id: series.key,
        type: "line",
        data: times.map((time, index) => [time, series.values[index] ?? null]),
        // A single point, as at the start of a game, would be an invisible line.
        showSymbol: times.length === 1,
        symbol: "circle",
        symbolSize: 8,
        emphasis: { disabled: true },
        lineStyle: stacked
          ? { width: 2, color: theme.surface }
          : { width: 2, color: colorOf(theme, series), cap: "round", join: "round" },
        itemStyle: { color: colorOf(theme, series), borderColor: theme.surface, borderWidth: 2 },
        areaStyle:
          panel.kind === "line" ? undefined : { color: colorOf(theme, series), opacity: stacked ? 0.85 : 0.1 },
        stack: stacked ? "total" : undefined,
        stackStrategy: "all",
      })),
      // Areas of two results on top of each other would be unreadable.
      ...(ghosts && !stacked ? ghostSeries(ghosts, hidden, theme) : []),
      ...(marks.length > 0
        ? [
            {
              id: "marks",
              type: "line",
              data: [],
              silent: true,
              markLine: {
          precision: MARK_PRECISION,
                silent: true,
                symbol: "none",
                label: { show: false },
                lineStyle: { color: theme.muted, type: "dashed", width: 1, opacity: 0.6 },
                data: marks.map((time) => ({ xAxis: time })),
              },
            },
          ]
        : []),
      ...panel.references.map(({ name, value }) => ({
        id: `reference:${name}`,
        type: "line",
        // The invisible line makes the axis include the value; the mark line is what people see.
        data: times.map((time) => [time, value]),
        showSymbol: false,
        silent: true,
        emphasis: { disabled: true },
        lineStyle: { opacity: 0 },
        markLine: {
          precision: MARK_PRECISION,
          silent: true,
          symbol: "none",
          lineStyle: { color: theme.muted, type: "dashed", width: 1 },
          label: { formatter: name, position: "insideEndTop", color: theme.muted, fontSize: 12 },
          data: [{ yAxis: value }],
        },
      })),
    ],
  };
}

export function phaseOption(
  panel: Panel,
  hidden: ReadonlySet<string>,
  theme: ChartTheme,
  ghosts: TimePanelInput["ghosts"] = null,
  transition = 0,
): EChartsCoreOption {
  const shown = panel.series.filter((series) => !hidden.has(series.key));
  return {
    ...base(theme),
    ...moving(transition),
    xAxis: { ...valueAxis(theme, panel.xLabel, "x"), scale: true },
    yAxis: { ...valueAxis(theme, "", "y"), scale: true },
    tooltip: { show: false },
    series: [
      ...(ghosts ? ghostSeries(ghosts, hidden, theme) : []), ...shown.flatMap((series) => {
      const color = colorOf(theme, series);
      const points = phasePoints(series);
      const line = { type: "line", showSymbol: false, emphasis: { disabled: true }, silent: true };
      return [
        { ...line, id: `${series.key}:path`, data: points, lineStyle: { width: 1.5, color, opacity: 0.22 } },
        { ...line, id: `${series.key}:trail`, data: points, lineStyle: { width: 2, color, cap: "round" } },
        {
          id: `${series.key}:dot`,
          type: "scatter",
          symbolSize: 12,
          silent: true,
          data: points.slice(-1),
          itemStyle: { color, borderColor: theme.surface, borderWidth: 2 },
        },
      ];
    })],
  };
}

export function phasePoints(series: PanelSeries): [number, number][] {
  const x = series.x ?? [];
  return series.values.flatMap((value, index) => {
    const across = x[index];
    return value === null || across === null || across === undefined ? [] : [[across, value] as [number, number]];
  });
}

export function fanOption(
  band: Band,
  times: readonly number[],
  timeUnit: string,
  theme: ChartTheme,
  /** Measured values to judge the band by. */
  points: readonly [number, number][] = [],
  calendar: Calendar | null = null,
): EChartsCoreOption {
  const color = theme.series[0]!;
  const layer = (id: string, values: number[], opacity: number) => ({
    id,
    type: "line",
    stack: "band",
    stackStrategy: "all",
    data: times.map((time, index) => [time, values[index]]),
    symbol: "none", // no dots on the edges of a band under the pointer
    silent: true,
    emphasis: { disabled: true },
    lineStyle: { opacity: 0 },
    areaStyle: { color, opacity },
  });
  const difference = (high: number[], low: number[]) => high.map((value, index) => value - low[index]!);
  return {
    ...base(theme),
    dataZoom: zoom,
    xAxis: timeAxis(theme, times, timeUnit, calendar),
    yAxis: { ...valueAxis(theme, "", "y"), scale: true },
    tooltip: {
      ...tooltip(theme),
      trigger: "axis",
      axisPointer: { type: "line", lineStyle: { color: theme.muted, width: 1, type: "solid" } },
      formatter: (params: AxisPointerParam[]) => {
        const at = locate(times, params[0]?.axisValue ?? 0).index;
        const range = (low: number[], high: number[]) => `${formatNumber(low[at])} to ${formatNumber(high[at])}`;
        return tooltipBody(timeTitle(times[at], timeUnit, calendar), [
          { color, value: formatNumber(band.p50[at]), name: "median" },
          { color: null, value: range(band.p25, band.p75), name: "middle 50%" },
          { color: null, value: range(band.p05, band.p95), name: "middle 90%" },
          ...points
            .filter(([time]) => locate(times, time).index === at)
            .map(([, value]) => ({ color: theme.ink, value: formatNumber(value), name: "measured" })),
        ]);
      },
    },
    series: [
      layer("base", band.p05, 0),
      layer("low", difference(band.p25, band.p05), 0.16),
      layer("middle", difference(band.p75, band.p25), 0.36),
      layer("high", difference(band.p95, band.p75), 0.16),
      {
        id: "median",
        type: "line",
        data: times.map((time, index) => [time, band.p50[index]]),
        showSymbol: false,
        silent: true,
        emphasis: { disabled: true },
        lineStyle: { width: 2, color },
        itemStyle: { color },
      },
      ...(points.length > 0
        ? [
            {
              id: "measured",
              type: "scatter",
              symbolSize: 8,
              silent: true,
              data: points,
              itemStyle: { color: theme.ink, borderColor: theme.surface, borderWidth: 1.5 },
            },
          ]
        : []),
    ],
  };
}

export type Marker = { value: number; name: string; strong: boolean };

/** Histogram on a true number axis, so that marked values stand where they belong. */
export function posteriorOption(bins: readonly Bin[], markers: readonly Marker[], unitLabel: string, theme: ChartTheme): EChartsCoreOption {
  const color = theme.series[0]!;
  const total = bins.reduce((sum, bin) => sum + bin.count, 0) || 1;
  const edges = [...bins.map((bin) => bin.from), ...markers.map((marker) => marker.value), bins.at(-1)?.to ?? 0];
  const [low, high] = [Math.min(...edges), Math.max(...edges)];
  const room = (high - low) * 0.04 || Math.abs(high) * 0.1 || 1;
  return {
    ...base(theme),
    grid: { left: 14, right: 14, top: 14, bottom: 42, outerBoundsMode: "none" },
    xAxis: {
      ...valueAxis(theme, unitLabel, "x"),
      min: low - room,
      max: high + room,
      splitNumber: 4,
      axisLabel: { color: theme.muted, fontSize: 12, hideOverlap: true, showMinLabel: false, showMaxLabel: false, formatter: (value: number) => formatCompact(value) },
    },
    yAxis: { ...valueAxis(theme, "", "y"), show: false },
    tooltip: {
      ...tooltip(theme),
      trigger: "axis",
      axisPointer: { type: "line", lineStyle: { color: theme.muted, width: 1, type: "solid" } },
      formatter: (params: AxisPointerParam[]) => {
        const at = params[0]?.axisValue ?? 0;
        const bin = bins.find((item) => at <= item.to) ?? bins.at(-1)!;
        return tooltipBody(`${formatNumber(bin.from)} to ${formatNumber(bin.to)}`, [
          { color, value: formatPercent(bin.count / total), name: "of the samples" },
        ]);
      },
    },
    series: [
      {
        type: "bar",
        data: bins.map((bin) => [(bin.from + bin.to) / 2, bin.count]),
        barCategoryGap: 1,
        barMaxWidth: 60,
        emphasis: { disabled: true },
        itemStyle: { color, opacity: 0.55 },
        markLine: {
          precision: MARK_PRECISION,
          silent: true,
          symbol: "none",
          label: { show: false },
          data: markers.map(({ value, strong }) => ({
            xAxis: value,
            lineStyle: { color: strong ? theme.ink : theme.muted, type: strong ? "solid" : "dashed", width: strong ? 2 : 1.5 },
          })),
        },
      },
    ],
  };
}

/** Signed shares of the feedback loops, stacked away from zero in both directions. */
export function dominanceOption(
  input: {
    shown: readonly LoopSeries[];
    others: { positive: number[]; negative: number[] } | null;
    selected: string | null;
    times: readonly number[];
    timeUnit: string;
    calendar?: Calendar | null;
  },
  theme: ChartTheme,
): EChartsCoreOption {
  const { shown, others, selected, times, timeUnit, calendar = null } = input;
  const rest = others
    ? [
        { id: "other:positive", name: "Other loops", scores: others.positive, color: theme.axis },
        { id: "other:negative", name: "Other loops", scores: others.negative, color: theme.axis },
      ]
    : [];
  const layers = [...shown.map((loop) => ({ ...loop, color: theme.series[loop.slot ?? 0]! })), ...rest];
  return {
    ...base(theme),
    dataZoom: zoom,
    xAxis: timeAxis(theme, times, timeUnit, calendar),
    yAxis: {
      ...valueAxis(theme, "", "y"),
      min: -1,
      max: 1,
      interval: 0.5,
      axisLabel: { color: theme.muted, fontSize: 12, formatter: (value: number) => formatPercent(Math.abs(value)) },
    },
    tooltip: {
      ...tooltip(theme),
      trigger: "axis",
      axisPointer: { type: "line", lineStyle: { color: theme.muted, width: 1, type: "solid" } },
      formatter: (params: AxisPointerParam[]) => {
        const index = params[0]?.dataIndex ?? 0;
        const rows = layers
          .filter((layer) => Math.abs(layer.scores[index] ?? 0) >= 0.005)
          .sort((a, b) => Math.abs(b.scores[index]!) - Math.abs(a.scores[index]!))
          .map(({ color, name, scores }) => ({ color, value: formatPercent(Math.abs(scores[index]!)), name }));
        return tooltipBody(timeTitle(times[index], timeUnit, calendar), rows);
      },
    },
    series: layers.map((layer) => ({
      id: layer.id,
      type: "line",
      stack: "share",
      stackStrategy: "samesign",
      data: times.map((time, index) => [time, layer.scores[index] ?? 0]),
      showSymbol: false,
      silent: true,
      emphasis: { disabled: true },
      lineStyle: { width: 1, color: theme.surface },
      itemStyle: { color: layer.color },
      areaStyle: { color: layer.color, opacity: selected === null || selected === layer.id ? 0.85 : 0.25 },
    })),
  };
}

/** Policies as points: one objective across, one up. */
export function tradeoffOption(
  input: {
    points: readonly { x: number; y: number }[];
    present: { x: number; y: number };
    selected: number;
    names: readonly [string, string];
    describe: (index: number) => string;
  },
  theme: ChartTheme,
): EChartsCoreOption {
  const { points, present, selected, names, describe } = input;
  const color = theme.series[0]!;
  const show = (title: string, { x, y }: { x: number; y: number }) =>
    tooltipBody(title, [
      { color: null, value: formatNumber(x), name: names[0] },
      { color: null, value: formatNumber(y), name: names[1] },
    ]);
  return {
    ...base(theme),
    xAxis: { ...valueAxis(theme, names[0], "x"), scale: true },
    yAxis: { ...valueAxis(theme, "", "y"), scale: true },
    tooltip: {
      ...tooltip(theme),
      trigger: "item",
      formatter: (item: { seriesId: string; dataIndex: number }) =>
        item.seriesId === "present" ? show("Present policy", present) : show(describe(item.dataIndex), points[item.dataIndex]!),
    },
    series: [
      {
        id: "front",
        type: "scatter",
        cursor: "pointer",
        data: points.map(({ x, y }, index) => ({
          value: [x, y],
          symbolSize: index === selected ? 18 : 11,
          itemStyle: { color, borderColor: index === selected ? theme.ink : theme.surface, borderWidth: index === selected ? 3 : 1.5 },
        })),
      },
      {
        id: "present",
        type: "scatter",
        symbol: "diamond",
        symbolSize: 16,
        cursor: "default",
        data: [[present.x, present.y]],
        itemStyle: { color: theme.surface, borderColor: theme.ink, borderWidth: 2 },
      },
    ],
  };
}

export type OverlaySeries = { key: string; name: string; slot: number; times: readonly number[]; values: Series };

/** The same variable of several runs, each with its own time points. */
export function overlayOption(series: readonly OverlaySeries[], hidden: ReadonlySet<string>, timeUnit: string, theme: ChartTheme, calendar: Calendar | null = null): EChartsCoreOption {
  const shown = series.filter((item) => !hidden.has(item.key));
  const start = Math.min(...series.map((item) => item.times[0] ?? Infinity));
  const stop = Math.max(...series.map((item) => item.times.at(-1) ?? -Infinity));
  return {
    ...base(theme),
    dataZoom: zoom,
    xAxis: timeAxis(theme, [start, stop], timeUnit, calendar),
    yAxis: { ...valueAxis(theme, "", "y"), scale: true },
    tooltip: {
      ...tooltip(theme),
      trigger: "axis",
      axisPointer: { type: "line", snap: false, lineStyle: { color: theme.muted, width: 1, type: "solid" } },
      formatter: (params: AxisPointerParam[]) => {
        const time = params[0]?.axisValue ?? start;
        const rows = shown.map((item) => {
          const inside = time >= item.times[0]! && time <= item.times.at(-1)!;
          const value = inside ? sample(item.values, locate(item.times, time)) : null;
          return { color: colorOf(theme, item), value: formatNumber(value), name: item.name };
        });
        return tooltipBody(timeTitle(time, timeUnit, calendar), rows);
      },
    },
    series: shown.map((item) => ({
      id: item.key,
      type: "line",
      data: item.times.map((time, index) => [time, item.values[index] ?? null]),
      showSymbol: false,
      emphasis: { disabled: true },
      lineStyle: { width: 2, color: colorOf(theme, item), cap: "round", join: "round" },
      itemStyle: { color: colorOf(theme, item) },
    })),
  };
}

export function histogramOption(bins: readonly Bin[], unitLabel: string, theme: ChartTheme): EChartsCoreOption {
  const centre = (bin: Bin) => (bin.from + bin.to) / 2;
  return {
    ...base(theme),
    xAxis: {
      ...valueAxis(theme, unitLabel, "x"),
      type: "category",
      data: bins.map((bin) => formatCompact(centre(bin))),
      axisLabel: { color: theme.muted, fontSize: 12, hideOverlap: true },
    },
    yAxis: { ...valueAxis(theme, "", "y"), minInterval: 1 },
    tooltip: {
      ...tooltip(theme),
      trigger: "axis",
      axisPointer: { type: "shadow", shadowStyle: { color: theme.muted, opacity: 0.12 } },
      formatter: (params: AxisPointerParam[]) => {
        const bin = bins[params[0]?.dataIndex ?? 0]!;
        return tooltipBody(`${formatNumber(bin.from)} to ${formatNumber(bin.to)}`, [
          { color: theme.series[0]!, value: String(bin.count), name: bin.count === 1 ? "run" : "runs" },
        ]);
      },
    },
    series: [
      {
        type: "bar",
        data: bins.map((bin) => bin.count),
        barCategoryGap: 2,
        itemStyle: { color: theme.series[0], borderRadius: [4, 4, 0, 0] },
      },
    ],
  };
}

export function influenceOption(
  rows: readonly { name: string; value: number }[],
  theme: ChartTheme,
): EChartsCoreOption {
  return {
    ...base(theme),
    grid: { left: 12, right: 24, top: 4, bottom: 42, outerBoundsMode: "none" },
    xAxis: { ...valueAxis(theme, "Rank correlation with the final value", "x"), min: -1, max: 1, interval: 0.5 },
    yAxis: { type: "category", inverse: true, data: rows.map((row) => row.name), show: false },
    tooltip: {
      ...tooltip(theme),
      trigger: "axis",
      axisPointer: { type: "none" },
      formatter: (params: AxisPointerParam[]) => {
        const row = rows[params[0]?.dataIndex ?? 0]!;
        return tooltipBody(row.name, [
          { color: row.value < 0 ? theme.negative : theme.positive, value: formatNumber(row.value, 2), name: "rank correlation" },
        ]);
      },
    },
    series: [
      {
        type: "bar",
        barWidth: 14,
        data: rows.map((row) => ({
          value: row.value,
          itemStyle: {
            color: row.value < 0 ? theme.negative : theme.positive,
            borderRadius: row.value < 0 ? [4, 0, 0, 4] : [0, 4, 4, 0],
          },
        })),
        markLine: {
          precision: MARK_PRECISION,
          silent: true,
          symbol: "none",
          label: { show: false },
          lineStyle: { color: theme.axis, type: "solid", width: 1 },
          data: [{ xAxis: 0 }],
        },
      },
      {
        // Names sit above their bar, so that long ones never fight the plot for width.
        type: "bar",
        barWidth: 14,
        barGap: "-100%",
        silent: true,
        itemStyle: { color: "transparent" },
        data: rows.map(() => -1),
        label: {
          show: true,
          position: "insideTopLeft",
          offset: [-4, -18],
          color: theme.ink,
          fontSize: 13,
          formatter: (item: { dataIndex: number }) => {
            const row = rows[item.dataIndex]!;
            return `${row.name}  ${formatNumber(row.value, 2)}`;
          },
        },
      },
    ],
  };
}

export function convergenceOption(
  history: readonly { evaluation: number; value: number; best: number }[],
  theme: ChartTheme,
): EChartsCoreOption {
  return {
    ...base(theme),
    xAxis: { ...valueAxis(theme, "Evaluation", "x"), min: history[0]?.evaluation, max: history.at(-1)?.evaluation },
    yAxis: { ...valueAxis(theme, "", "y"), scale: true },
    tooltip: {
      ...tooltip(theme),
      trigger: "axis",
      axisPointer: { type: "line", lineStyle: { color: theme.muted, width: 1, type: "solid" } },
      formatter: (params: AxisPointerParam[]) => {
        const point = history[params[0]?.dataIndex ?? 0]!;
        return tooltipBody(`Evaluation ${point.evaluation}`, [
          { color: theme.series[0]!, value: formatNumber(point.best), name: "best so far" },
          { color: theme.axis, value: formatNumber(point.value), name: "this evaluation" },
        ]);
      },
    },
    series: [
      {
        type: "scatter",
        symbolSize: 5,
        silent: true,
        itemStyle: { color: theme.axis },
        data: history.map((point) => [point.evaluation, point.value]),
      },
      {
        type: "line",
        step: "end",
        showSymbol: false,
        emphasis: { disabled: true },
        lineStyle: { width: 2, color: theme.series[0] },
        itemStyle: { color: theme.series[0] },
        data: history.map((point) => [point.evaluation, point.best]),
      },
    ],
  };
}
