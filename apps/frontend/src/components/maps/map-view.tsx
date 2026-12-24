"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Dataset, MapSpec, Series } from "@/lib/api";
import { CHART_THEMES, type ChartTheme } from "@/lib/chart-theme";
import { timeCell, timeHeading } from "@/lib/dates";
import { formatCompact, formatNumber } from "@/lib/format";
import { useThemeName } from "@/lib/hooks";
import { arrowPath, fitProjection, largestRadius, mapScales, radiusOf, rampColor, ringsPath, shareOf, type MapScales, type Position } from "@/lib/maps";
import { humanize, type LabelLookup } from "@/lib/names";
import { locate, sample, type PlaybackClock } from "@/lib/playback";
import { useCalendar } from "../charts/calendar";
import { ChartCard, DataTable, sampleRows } from "../charts/chart-card";
import { tooltipBody, type TooltipRow } from "../charts/tooltip";
import { useFrame } from "../charts/use-clock";
import { AddMap } from "../stories/add-to-story";
import { Select } from "../ui/field";

const WIDEST_ARROW = 11;

/** Width of an element, for drawings whose text must not shrink with them. */
export function useWidth(): [(element: HTMLElement | null) => (() => void) | void, number] {
  const [width, setWidth] = useState(0);
  const ref = useCallback((element: HTMLElement | null) => {
    if (!element) return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.round(entry!.contentRect.width)));
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  return [ref, width];
}

type Props = {
  map: MapSpec;
  times: readonly number[];
  /** All scenarios of the run: they share one scale. */
  datasets: readonly Dataset[];
  /** Scenarios to choose from. */
  shown: readonly Dataset[];
  dataset: Dataset;
  clock: PlaybackClock;
  labels: LabelLookup;
  onShow?: (name: string) => void;
};

/** Values of a run at the places of a dimension, at the moment of the playback clock. */
export function MapView({ map, times, datasets, shown, dataset, clock, labels, onShow }: Props) {
  const theme = CHART_THEMES[useThemeName()];
  const scales = useMemo(() => mapScales(map, datasets), [map, datasets]);
  const [frame, width] = useWidth();
  return (
    <ChartCard
      title={map.title}
      unit={map.unit}
      table={() => <MapTables map={map} times={times} dataset={dataset} labels={labels} />}
      menu={<AddMap map={map} dataset={dataset.name} />}
    >
      {shown.length > 1 && onShow && (
        <label className="flex items-center gap-2 self-start text-sm">
          <span className="text-muted">Map shows</span>
          <Select className="!h-8 !w-auto" value={dataset.name} onChange={(event) => onShow(event.target.value)}>
            {shown.map((item) => (
              <option key={item.name} value={item.name}>
                {item.title}
              </option>
            ))}
          </Select>
        </label>
      )}
      <div ref={frame} className="relative min-h-60">
        {width > 0 && <Drawing map={map} times={times} dataset={dataset} clock={clock} scales={scales} theme={theme} width={width} labels={labels} />}
      </div>
      <MapLegend map={map} scales={scales} theme={theme} labels={labels} />
    </ChartCard>
  );
}

type Active = { kind: "place" | "flow"; index: number; x: number; y: number };

/** Room around the places: circles and names stand there. */
const MARGIN = { circles: 70, shapes: 20 };

function useLayout(map: MapSpec, width: number) {
  return useMemo(() => {
    const places = map.places.map((place): Position => [place.x, place.y]);
    const points = [...places, ...map.places.flatMap((place) => place.shape.flat())];
    const margin = points.length > places.length ? MARGIN.shapes : MARGIN.circles;
    // The height follows the shape of the map, within limits that keep it on the screen.
    const probe = fitProjection(points, map.coordinates, { width, height: 1e6, margin });
    const ys = points.map((point) => probe.to(point)[1]);
    const needed = ys.reduce((high, y) => Math.max(high, y), -Infinity) - ys.reduce((low, y) => Math.min(low, y), Infinity) + 2 * margin;
    const height = Math.round(Math.min(440, Math.max(240, needed)));
    const { to } = fitProjection(points, map.coordinates, { width, height, margin });
    const centers = places.map(to);
    return { height, centers, largest: largestRadius(centers), shapes: map.places.map((place) => ringsPath(place.shape, to)) };
  }, [map, width]);
}

function Drawing({
  map,
  times,
  dataset,
  clock,
  scales,
  theme,
  width,
  labels,
}: {
  map: MapSpec;
  times: readonly number[];
  dataset: Dataset;
  clock: PlaybackClock;
  scales: MapScales;
  theme: ChartTheme;
  width: number;
  labels: LabelLookup;
}) {
  const { height, centers, largest, shapes } = useLayout(map, width);
  const groups = useRef<(SVGGElement | null)[]>([]);
  const numbers = useRef<(SVGTSpanElement | null)[]>([]);
  const arrows = useRef<(SVGPathElement | null)[]>([]);
  const tip = useRef<HTMLDivElement>(null);
  const [active, setActive] = useState<Active | null>(null);
  const calendar = useCalendar();
  const indexOf = useMemo(() => new Map(map.places.map((place, index) => [place.name, index])), [map]);
  const totals = useMemo(() => {
    const ends = (name: string, end: "from" | "to") => map.flows.filter((flow) => flow[end] === name && flow.from !== flow.to).map((flow) => flow.variable);
    return map.places.map((place) => ({ arriving: ends(place.name, "to"), leaving: ends(place.name, "from") }));
  }, [map]);

  const draw = useCallback(
    (time: number) => {
      const at = locate(times, time);
      const value = (id: string | null): number | null => (id === null ? null : sample(dataset.series[id] ?? ([] as Series), at));
      const radii = map.places.map((place, index) =>
        place.size !== null ? radiusOf(value(place.size), scales.size, largest) : shapes[index] ? 0 : largest * 0.75,
      );
      const write = (number: number | null, unit: string) => `${formatNumber(number)}${unit ? ` ${unit}` : ""}`;
      map.places.forEach((place, index) => {
        const group = groups.current[index];
        if (!group) return;
        const color = value(place.color);
        const fill = color === null ? theme.grid : rampColor(theme.sequential, shareOf(color, scales.color));
        const [shape, circle] = ["shape", "circle"].map((part) => group.querySelector(`[data-part=${part}]`));
        shape?.setAttribute("fill", place.size === null ? fill : theme.grid);
        circle?.setAttribute("fill", fill);
        circle?.setAttribute("r", radii[index]!.toFixed(1));
        const number = numbers.current[index];
        if (number) number.textContent = formatCompact(color);
        const label = `${place.label}: ${write(color, map.unit)}`;
        if (group.getAttribute("aria-label") !== label) group.setAttribute("aria-label", label);
      });
      scales.flows.forEach((flow, index) => {
        const arrow = arrows.current[index];
        const [from, to] = [indexOf.get(flow.from), indexOf.get(flow.to)];
        if (!arrow || from === undefined || to === undefined) return;
        const strength = value(flow.variable) ?? 0;
        const thickness = scales.flow > 0 ? (Math.abs(strength) / scales.flow) * WIDEST_ARROW : 0;
        arrow.style.display = thickness < 0.3 ? "none" : "";
        if (thickness < 0.3) return;
        // The light edge that parts crossing arrows would hide a thin one.
        arrow.style.strokeWidth = String(Math.min(1, thickness / 5));
        // A negative flow moves the other way.
        const [start, end] = strength < 0 ? [to, from] : [from, to];
        arrow.setAttribute("d", arrowPath(centers[start]!, centers[end]!, Math.max(1, thickness), [Math.max(16, radii[start]! + 3), Math.max(16, radii[end]! + 3)]));
      });
      if (!active || !tip.current) return;
      const heading = calendar ? timeCell(time, calendar) : `Time ${formatNumber(time)}`;
      const total = (ids: readonly string[]) => ids.reduce((sum, id) => sum + (value(id) ?? 0), 0);
      const rows: TooltipRow[] = [];
      let title = "";
      if (active.kind === "flow") {
        const flow = scales.flows[active.index];
        if (!flow) return;
        const [from, to] = [flow.from, flow.to].map((name) => map.places[indexOf.get(name)!]!.label);
        title = `${from} to ${to}`;
        rows.push({ color: null, value: write(value(flow.variable), map.flow_unit), name: heading });
      } else {
        const place = map.places[active.index]!;
        title = `${place.label}, ${heading.charAt(0).toLowerCase()}${heading.slice(1)}`;
        rows.push({ color: null, value: write(value(place.color), map.unit), name: labels(map.color).label });
        if (place.size !== null && place.size !== place.color) rows.push({ color: null, value: formatNumber(value(place.size)), name: labels(map.size!).label });
        const { arriving, leaving } = totals[active.index]!;
        if (arriving.length > 0) rows.push({ color: null, value: write(total(arriving), map.flow_unit), name: "arriving" });
        if (leaving.length > 0) rows.push({ color: null, value: write(total(leaving), map.flow_unit), name: "leaving" });
      }
      tip.current.replaceChildren(tooltipBody(title, rows));
    },
    [map, times, dataset, scales, theme, centers, largest, shapes, indexOf, totals, active, calendar, labels],
  );
  useFrame(clock, draw);
  useEffect(() => {
    if (!active) return;
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && setActive(null);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [active]);

  const names = map.places.length <= 40;
  const values = map.places.length <= 12;
  return (
    <>
      <svg
        width={width}
        height={height}
        role="group"
        aria-label={`Map of ${labels(map.color).label} by ${humanize(map.dimension)}`}
        className="block"
        onPointerLeave={() => setActive(null)}
      >
        {map.places.map((place, index) => {
          const [x, y] = centers[index]!;
          const plain = !shapes[index];
          const enter = () => setActive({ kind: "place", index, x, y });
          return (
            <g
              key={place.name}
              ref={(element) => {
                groups.current[index] = element;
              }}
              tabIndex={0}
              role="img"
              className="cursor-default outline-none [&:focus-visible>[data-part]]:stroke-dye [&:focus-visible>[data-part]]:stroke-[3]"
              onPointerEnter={enter}
              onFocus={enter}
              onBlur={() => setActive(null)}
            >
              {shapes[index] && <path data-part="shape" d={shapes[index]} fillRule="evenodd" stroke={theme.surface} strokeWidth={1.5} strokeLinejoin="round" />}
              {(plain || place.size !== null) && <circle data-part="circle" cx={x} cy={y} stroke={theme.muted} strokeWidth={1.25} />}
            </g>
          );
        })}
        {scales.flows.map((flow, index) => (
          <path
            key={flow.variable}
            ref={(element) => {
              arrows.current[index] = element;
            }}
            fill={theme.ink}
            fillOpacity={active?.kind === "flow" && active.index === index ? 1 : 0.72}
            stroke={theme.surface}
            onPointerEnter={(event) => {
              const box = event.currentTarget.getBBox();
              setActive({ kind: "flow", index, x: box.x + box.width / 2, y: box.y + box.height / 2 });
            }}
          />
        ))}
        {active?.kind === "place" && shapes[active.index] && (
          <path d={shapes[active.index]} fill="none" stroke={theme.ink} strokeWidth={2} strokeLinejoin="round" className="pointer-events-none" />
        )}
        {names &&
          map.places.map((place, index) => {
            const [x, y] = centers[index]!;
            const below = shapes[index] && place.size === null ? 4 : largest * (place.size === null ? 0.75 : 1) + 15;
            return (
              <text
                key={place.name}
                x={x}
                y={y + below}
                textAnchor="middle"
                aria-hidden
                className="pointer-events-none text-[13px] font-semibold"
                fill={theme.ink}
                stroke={theme.surface}
                strokeWidth={3.5}
                paintOrder="stroke"
                strokeLinejoin="round"
              >
                {place.label}
                {values && (
                  <tspan
                    ref={(element) => {
                      numbers.current[index] = element;
                    }}
                    x={x}
                    dy={15}
                    className="tabular text-[12px] font-normal"
                  />
                )}
              </text>
            );
          })}
      </svg>
      <div
        ref={tip}
        aria-hidden
        hidden={!active}
        className="pointer-events-none absolute z-20 w-max max-w-64 rounded-[4px] border border-line-strong bg-panel px-2.5 py-2 text-[13px]"
        style={active ? tipPlace(active, width) : undefined}
      />
    </>
  );
}

/** Beside the mark, on the side with more room. */
const tipPlace = ({ x, y }: Active, width: number): React.CSSProperties =>
  x > width / 2 ? { right: width - x + 26, top: Math.max(0, y - 34) } : { left: x + 26, top: Math.max(0, y - 34) };

function MapLegend({ map, scales, theme, labels }: { map: MapSpec; scales: MapScales; theme: ChartTheme; labels: LabelLookup }) {
  const [low, high] = scales.color;
  return (
    <div className="flex flex-wrap items-center gap-x-6 gap-y-2 text-sm text-muted">
      <div className="flex items-center gap-2">
        <span>{labels(map.color).label}</span>
        <span className="tabular">{formatNumber(low, 3)}</span>
        <span aria-hidden className="h-3 w-28 rounded-[3px] border border-line-strong" style={{ background: `linear-gradient(to right, ${theme.sequential.join(",")})` }} />
        <span className="tabular">{formatNumber(high, 3)}</span>
      </div>
      {map.size !== null && scales.size > 0 && (
        <div className="flex items-center gap-2">
          <svg aria-hidden width={24} height={24}>
            <circle cx={12} cy={12} r={11} fill="none" stroke={theme.muted} strokeWidth={1.25} />
            <circle cx={12} cy={17.5} r={5.5} fill="none" stroke={theme.muted} strokeWidth={1.25} />
          </svg>
          <span>
            {labels(map.size).label}, area up to <span className="tabular">{formatNumber(scales.size, 3)}</span>
          </span>
        </div>
      )}
      {scales.flows.length > 0 && scales.flow > 0 && (
        <div className="flex items-center gap-2">
          <svg aria-hidden width={34} height={24}>
            <path d="M1,6.500H18V1L33,12L18,23V17.500H1Z" fill={theme.ink} fillOpacity={0.72} />
          </svg>
          <span>
            up to <span className="tabular">{formatNumber(scales.flow, 3)}</span> {map.flow_unit}
          </span>
        </div>
      )}
      {scales.omitted > 0 && <span>{scales.omitted} weaker flows are not drawn.</span>}
    </div>
  );
}

function MapTables({ map, times, dataset, labels }: { map: MapSpec; times: readonly number[]; dataset: Dataset; labels: LabelLookup }) {
  const calendar = useCalendar();
  const label = new Map(map.places.map((place) => [place.name, place.label]));
  const table = (title: string, columns: readonly { name: string; id: string }[]) => (
    <DataTable
      caption={title}
      columns={[timeHeading("", calendar), ...columns.map((column) => column.name)]}
      rows={sampleRows(times.length, 30).map((row) => [timeCell(times[row], calendar), ...columns.map(({ id }) => formatNumber(dataset.series[id]?.[row]))])}
      className="max-h-64"
    />
  );
  const sizes = map.places.flatMap((place) => (place.size === null || place.size === place.color ? [] : [{ name: place.label, id: place.size }]));
  const flows = map.flows.filter((flow) => flow.from !== flow.to).map((flow) => ({ name: `${label.get(flow.from)} to ${label.get(flow.to)}`, id: flow.variable }));
  return (
    <div className="flex flex-col gap-4">
      {table(labels(map.color).label, map.places.map((place) => ({ name: place.label, id: place.color })))}
      {sizes.length > 0 && (
        <div>
          <h4 className="text-sm font-semibold">{labels(map.size!).label}</h4>
          {table(labels(map.size!).label, sizes)}
        </div>
      )}
      {flows.length > 0 && (
        <div>
          <h4 className="text-sm font-semibold">Flows between places {map.flow_unit && <span className="font-normal text-muted">{map.flow_unit}</span>}</h4>
          {table("Flows between places", flows)}
        </div>
      )}
    </div>
  );
}
