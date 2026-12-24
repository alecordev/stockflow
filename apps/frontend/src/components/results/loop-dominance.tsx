"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import type { Loops, Run } from "@/lib/api";
import { CHART_THEMES } from "@/lib/chart-theme";
import { timeCell, timeHeading, timeText, type Calendar } from "@/lib/dates";
import { diagramNodes, dominanceOrder, dominancePhases, dominantAt, planLoops, type LoopSeries } from "@/lib/dominance";
import { formatNumber, formatPercent } from "@/lib/format";
import { useThemeName } from "@/lib/hooks";
import type { LabelLookup } from "@/lib/names";
import { locate, type PlaybackClock } from "@/lib/playback";
import { useLoops } from "@/lib/queries";
import { useCalendar } from "../charts/calendar";
import { ChartCard, DataTable, sampleRows } from "../charts/chart-card";
import { EChart, type ECharts } from "../charts/echart";
import { dominanceOption } from "../charts/options";
import { useClockState, useFrame } from "../charts/use-clock";
import { Veil } from "../charts/veil";
import { LoopBadge } from "../diagram/loop-list";
import { ErrorNotice, Loading } from "../ui/feedback";

/** A loop to show in the diagram; `gentle` when it only follows the playback. */
export type LoopEmphasis = { nodes: readonly string[]; gentle: boolean } | null;

type Props = {
  run: Run;
  dataset: string;
  labels: LabelLookup;
  clock: PlaybackClock;
  onEmphasis: (emphasis: LoopEmphasis) => void;
};

/** Which feedback loops drive the behaviour at each time. */
export function LoopDominance(props: Props) {
  const loops = useLoops(props.run.id, props.dataset);
  if (loops.isPending) return <Loading what="feedback loops" />;
  if (loops.isError) return <ErrorNotice title="The loops could not be analysed" error={loops.error} />;
  if (loops.data.loops.length === 0) return <p className="text-muted">This model has no feedback loops, so inputs alone drive it.</p>;
  return <Dominance key={props.dataset} {...props} loops={loops.data} />;
}

function Dominance({ loops, labels, clock, onEmphasis }: Props & { loops: Loops }) {
  const theme = CHART_THEMES[useThemeName()];
  const { values: times, unit } = loops.time;
  const calendar = useCalendar();
  const { shown, others } = useMemo(() => planLoops(loops), [loops]);
  const phases = useMemo(() => dominancePhases(shown, times), [shown, times]);
  const [selected, setSelected] = useState<string | null>(null);
  const [follow, setFollow] = useState(true);
  const [current, setCurrent] = useState<LoopSeries | null>(null);
  const { playing } = useClockState(clock);
  const view = useMemo(() => ({ from: times[0] ?? 0, to: times.at(-1) ?? 1 }), [times]);

  const frame = useCallback((time: number) => setCurrent(dominantAt(shown, locate(times, time).index)), [shown, times]);
  useFrame(clock, frame);

  const chosen = shown.find((loop) => loop.id === selected) ?? null;
  const followed = follow && playing ? current : null;
  useEffect(() => {
    if (chosen) onEmphasis({ nodes: diagramNodes(chosen.nodes), gentle: false });
    else onEmphasis(followed ? { nodes: diagramNodes(followed.nodes), gentle: true } : null);
  }, [chosen, followed, onEmphasis]);
  useEffect(() => () => onEmphasis(null), [onEmphasis]);

  const option = useMemo(
    () => dominanceOption({ shown, others, selected, times, timeUnit: unit, calendar }, theme),
    [shown, others, selected, times, unit, calendar, theme],
  );
  const onReady = useCallback(
    (chart: ECharts) => {
      const canvas = chart.getZr();
      const seek = (event: { offsetX: number; offsetY: number }) => {
        const point = [event.offsetX, event.offsetY];
        if (chart.containPixel("grid", point)) clock.seek(chart.convertFromPixel("grid", point)[0]!);
      };
      canvas.on("click", seek);
      return () => {
        if (!chart.isDisposed()) canvas.off("click", seek);
      };
    },
    [clock],
  );
  const nameOf = (nodes: readonly string[]) => nodes.map((id) => labels(id).label).join(" › ");

  return (
    <ChartCard
      title="Which loops drive the behaviour"
      unit="share of all loops"
      table={() => (
        <DataTable
          caption="Share of each loop over time"
          columns={[timeHeading(unit, calendar), ...shown.map((loop) => loop.name)]}
          rows={sampleRows(times.length).map((row) => [
            timeCell(times[row], calendar),
            ...shown.map((loop) => formatNumber(loop.scores[row], 2)),
          ])}
        />
      )}
    >
      <p className="text-sm text-muted">
        Above the line, reinforcing loops drive change on; below it, balancing loops hold it back.
        {!loops.complete && " Only the strongest loops of this model were followed."}
      </p>
      <div className="relative">
        <EChart option={option} onReady={onReady} className="h-64" label={describe(phases, calendar)} />
        <Veil clock={clock} view={view} />
      </div>
      <p className="text-sm">
        {dominanceOrder(phases, (time) => (calendar ? timeText(time, unit, calendar) : formatNumber(time, 3)), calendar ? "" : unit)}
      </p>
      <ul className="mt-1 flex flex-col gap-0.5">
        {shown.map((loop) => {
          const on = selected === loop.id;
          return (
            <li key={loop.id}>
              <button
                type="button"
                aria-pressed={on}
                onClick={() => setSelected(on ? null : loop.id)}
                className={`flex w-full items-center gap-3 rounded-md px-2 py-1.5 text-left text-sm outline-offset-[-2px] ${on ? "bg-ink text-panel" : "hover:bg-ink/8"} ${!on && current?.id === loop.id ? "outline-2 outline-dye" : ""}`}
              >
                <span aria-hidden className="size-3 shrink-0 rounded-[3px]" style={{ background: theme.series[loop.slot ?? 0] }} />
                <LoopBadge polarity={loop.polarity} />
                <span className="min-w-0 flex-1 wrap-anywhere">
                  <span className="font-semibold">{loop.name}</span> {nameOf(loop.nodes)}
                </span>
                <span className="tabular font-semibold">{formatPercent(loop.share)}</span>
              </button>
            </li>
          );
        })}
        {others && (
          <li className="flex items-center gap-3 px-2 py-1.5 text-sm text-muted">
            <span aria-hidden className="size-3 shrink-0 rounded-[3px]" style={{ background: theme.axis }} />
            Other loops together
          </li>
        )}
      </ul>
      <label className="mt-1 flex items-center gap-2 text-sm">
        <input type="checkbox" className="size-4 accent-ink" checked={follow} onChange={(event) => setFollow(event.target.checked)} />
        Show the leading loop in the diagram during playback
      </label>
    </ChartCard>
  );
}

const describe = (phases: ReturnType<typeof dominancePhases>, calendar: Calendar | null) =>
  `Shares of the feedback loops over time. ${phases.map(({ from, to, loop }) => `${loop.name} leads from ${timeCell(from, calendar)} to ${timeCell(to, calendar)}`).join(", ")}`;
