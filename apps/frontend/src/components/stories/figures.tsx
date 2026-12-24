"use client";

import { Pause, Play, RotateCcw } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { isTooLarge, type Block, type Dataset, type Run, type SimulateResult } from "@/lib/api";
import { formatDate, timeText } from "@/lib/dates";
import { defaultRange, readConstants, type Constant } from "@/lib/definition";
import { formatNumber } from "@/lib/format";
import { useDebounced, useReducedMotion } from "@/lib/hooks";
import { createLabelLookup, expandNames } from "@/lib/names";
import { planPanels } from "@/lib/panels";
import { PlaybackClock } from "@/lib/playback";
import { useLive, useResults, useRunSource } from "@/lib/queries";
import { ruleSpans, ruleStates } from "@/lib/rules";
import { changeInWords, sliderBase, sliderRequest, specsFor, specsOf, type RunBlock } from "@/lib/stories";
import { ResultCalendar, useCalendar } from "../charts/calendar";
import { LiveChart } from "../charts/live-chart";
import { useClockState, useFrame } from "../charts/use-clock";
import { Diagram } from "../diagram/diagram";
import { MapView } from "../maps/map-view";
import { Button } from "../ui/button";
import { ErrorNotice, LoadError, Loading, Notice } from "../ui/feedback";
import { ConstantSliders } from "../workspace/constant-sliders";

type Of<K extends Block["kind"]> = Extract<Block, { kind: K }>;

/** A block that shows a run. Everything comes from the stored run, except the picture of the model. */
export function Figure({ block, run }: { block: RunBlock; run: Run | undefined }) {
  if (block.kind === "diagram") return run ? <DiagramFigure run={run} /> : <Loading what="diagram" />;
  return <ResultFigure block={block} run={run} />;
}

function ResultFigure({ block, run }: { block: Exclude<RunBlock, { kind: "diagram" }>; run: Run | undefined }) {
  const results = useResults(block.run_id, block.run_id !== "");
  if (results.isError) return <LoadError what="the results of this run" error={results.error} onRetry={() => void results.refetch()} />;
  if (!results.data || !run) return <Loading what="results" className="min-h-60 rounded-lg border border-line bg-panel" />;
  const result = results.data;
  if (result.kind !== "simulate" || result.datasets.length === 0) return <Notice tone="warn">This block needs the results of a simulation.</Notice>;
  return (
    <ResultCalendar time={result.time}>
      {block.kind === "chart" && <ChartFigure block={block} result={result} />}
      {block.kind === "numbers" && <NumbersFigure block={block} result={result} />}
      {block.kind === "sliders" && <SlidersFigure block={block} run={run} result={result} />}
      {block.kind === "map" && <MapFigure block={block} result={result} />}
    </ResultCalendar>
  );
}

const missing = (what: string) => <Notice tone="warn">{what} is not in this run any more. Edit the story to choose something else.</Notice>;

function ChartFigure({ block, result }: { block: Of<"chart">; result: SimulateResult }) {
  const labels = useMemo(() => createLabelLookup(result.variables), [result]);
  const panels = useMemo(() => {
    const visible = new Set(block.datasets.length > 0 ? block.datasets : result.datasets.map((item) => item.name));
    return specsOf(block, result, labels).flatMap((spec) => planPanels(spec, result.datasets, visible, labels));
  }, [block, result, labels]);
  // Several scenarios are active at different times, so shading would belong to only one of the curves.
  const spans = useMemo(() => {
    const names = block.datasets.length > 0 ? block.datasets : result.datasets.map((item) => item.name);
    return names.length === 1 ? ruleSpans(result, result.datasets.find((item) => item.name === names[0])) : [];
  }, [block, result]);
  if (panels.length === 0) return missing("What this chart shows");
  return (
    <div className={`grid grid-cols-[minmax(0,1fr)] gap-4 ${panels.length > 1 ? "md:grid-cols-2" : ""}`}>
      {panels.map((panel) => (
        <LiveChart
          key={panel.id}
          panel={panel}
          times={result.time.values}
          timeUnit={result.time.unit}
          spans={spans}
          className={panels.length > 1 ? "h-64" : "h-80"}
        />
      ))}
    </div>
  );
}

function NumbersFigure({ block, result }: { block: Of<"numbers">; result: SimulateResult }) {
  const calendar = useCalendar();
  const labels = createLabelLookup(result.variables);
  const dataset = result.datasets.find((item) => item.name === block.dataset) ?? result.datasets.at(-1)!;
  const names = expandNames(block.variables, Object.keys(dataset.series));
  if (names.length === 0) return missing("What these numbers show");
  const last = result.time.values.at(-1) ?? 0;
  return (
    <div className="flex flex-col gap-2">
      <dl className="flex flex-wrap justify-center gap-3">
        {names.map((id) => {
          const { label, unit } = labels(id);
          const values = dataset.series[id]!;
          const [first, final] = [values[0] ?? null, values.at(-1) ?? null];
          return (
            <div key={id} className="flex min-w-48 flex-1 basis-48 flex-col rounded-lg border border-line bg-panel p-4">
              <dt className="text-sm text-muted">{label}</dt>
              <dd className="mt-1 text-3xl font-bold wrap-anywhere">
                {formatNumber(final)} {unit && <span className="text-sm font-normal text-muted">{unit}</span>}
              </dd>
              {first !== null && final !== null && <dd className="tabular mt-1 text-sm text-muted">{changeInWords(first, final)}</dd>}
            </div>
          );
        })}
      </dl>
      <p className="text-center text-sm text-muted">
        {result.datasets.length > 1 && `${dataset.title}, at `}
        {result.datasets.length > 1 ? "the end" : "At the end"}: {timeText(last, result.time.unit, calendar)}
      </p>
    </div>
  );
}

function SlidersFigure({ block, run, result }: { block: Of<"sliders">; run: Run; result: SimulateResult }) {
  const source = useRunSource(run.id);
  const [moved, setMoved] = useState<Record<string, number>>({});
  const labels = useMemo(() => createLabelLookup(result.variables), [result]);
  const start = useMemo(() => sliderBase(run, result), [run, result]);
  const constants = useMemo(() => {
    const known = new Map(readConstants(source.data?.definition ?? {}).map((constant) => [constant.id, constant]));
    return block.constants.flatMap((id): Constant[] => {
      const value = start.parameters[id];
      if (value === undefined) return [];
      const now = known.get(id);
      const [min, max, step] = now ? [now.min, now.max, now.step] : defaultRange(value);
      return [{ id, value, label: now?.label ?? labels(id).label, unit: now?.unit ?? "", doc: now?.doc ?? "", min: Math.min(min, value), max: Math.max(max, value), step }];
    });
  }, [block.constants, source.data, start, labels]);
  const still = Object.keys(moved).length === 0;
  const settled = useDebounced(moved, 70);
  const request = useMemo(
    () => (source.data && Object.keys(settled).length > 0 ? sliderRequest(run, source.data, start, settled, [...block.variables, ...ruleStates(result).map(({ id }) => id)]) : null),
    [source.data, settled, run, start, block.variables, result],
  );
  const live = useLive(request);
  // Until something moves, the stored result is shown: it is the run itself, not a repetition of it.
  const shown = still || !live.data ? { result, dataset: start } : { result: live.data.result, dataset: live.data.result.datasets.at(-1)! };
  const plan = (from: SimulateResult, dataset: Dataset) =>
    // One name for the curve before and after, so that both have the same colour.
    specsFor(block.variables, from, labels).flatMap((spec) => planPanels(spec, [{ ...dataset, name: "shown" }], new Set(["shown"]), labels));
  const ghosts = new Map(plan(result, start).map((panel) => [panel.id, panel]));
  const panels = plan(shown.result, shown.dataset);
  const spans = ruleSpans(shown.result, shown.dataset);

  if (constants.length === 0 || ghosts.size === 0) return missing("What these sliders move or show");
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] overflow-hidden rounded-lg border border-line bg-panel md:grid-cols-[17rem_minmax(0,1fr)]">
      <div className="flex flex-col max-md:border-b md:border-r">
        <ConstantSliders title="Try it" constants={constants} overrides={moved} onChange={setMoved} />
        <p className="px-4 pb-4 text-sm text-muted">
          {still ? "Move a slider: the simulation runs again at once." : "The faint line is the result before you moved anything."}
        </p>
      </div>
      <div className="flex min-w-0 flex-col gap-4 p-4 max-md:p-3">
        {source.isError && <LoadError what="the model of this run" error={source.error} onRetry={() => void source.refetch()} />}
        {live.isError && !still &&
          (isTooLarge(live.error) ? (
            <Notice tone="info">This model is too large to follow the sliders.</Notice>
          ) : (
            <ErrorNotice title="The model does not run with these values" error={live.error} />
          ))}
        {panels.map((panel) => {
          const ghost = ghosts.get(panel.id);
          return (
            <LiveChart
              key={panel.id}
              panel={panel}
              times={shown.result.time.values}
              timeUnit={result.time.unit}
              spans={spans}
              ghost={ghost && !still ? { panel: ghost, times: result.time.values } : null}
              className={panels.length > 1 ? "h-52" : "h-72"}
            />
          );
        })}
      </div>
    </div>
  );
}

function MapFigure({ block, result }: { block: Of<"map">; result: SimulateResult }) {
  const map = result.maps.find((item) => item.id === block.map);
  const dataset = result.datasets.find((item) => item.name === block.dataset) ?? result.datasets.at(-1)!;
  const labels = useMemo(() => createLabelLookup(result.variables), [result]);
  const clock = useMemo(() => new PlaybackClock(result.time.values[0] ?? 0, result.time.values.at(-1) ?? 0), [result]);
  const reduced = useReducedMotion();
  useEffect(() => clock.setReducedMotion(reduced), [clock, reduced]);
  useEffect(() => () => clock.pause(), [clock]);
  if (!map) return missing("This map");
  return (
    <div className="flex flex-col gap-2">
      <MapView map={map} times={result.time.values} datasets={result.datasets} shown={[dataset]} dataset={dataset} clock={clock} labels={labels} />
      <Player clock={clock} unit={result.time.unit} what={map.title} />
    </div>
  );
}

/** Small playback controls that belong to one figure; the page of a run has one bar for everything. */
function Player({ clock, unit, what }: { clock: PlaybackClock; unit: string; what: string }) {
  const { playing } = useClockState(clock);
  const calendar = useCalendar();
  const slider = useRef<HTMLInputElement>(null);
  const readout = useRef<HTMLSpanElement>(null);
  const span = clock.stop - clock.start;
  const frame = useCallback(
    (time: number) => {
      const share = span > 0 ? (time - clock.start) / span : 1;
      const text = calendar ? formatDate(calendar.stampAt(time)) : `${formatNumber(time, 3)} ${unit}`;
      if (slider.current) {
        slider.current.value = String(share);
        slider.current.style.setProperty("--fill", `${share * 100}%`);
        slider.current.setAttribute("aria-valuetext", text);
      }
      if (readout.current) readout.current.textContent = text;
    },
    [clock, span, unit, calendar],
  );
  useFrame(clock, frame);
  return (
    <div role="group" aria-label={`Playback of ${what}`} className="flex items-center gap-3 px-1">
      <Button size="icon" className="!rounded-full" aria-label={playing ? "Pause" : "Play"} title={playing ? "Pause" : "Play"} onClick={() => clock.toggle()}>
        {playing ? <Pause aria-hidden className="size-4" /> : <Play aria-hidden className="size-4 translate-x-px" />}
      </Button>
      <input
        ref={slider}
        type="range"
        className="slider min-w-0 flex-1"
        aria-label="Time"
        min={0}
        max={1}
        step={0.005}
        defaultValue={1}
        onPointerDown={() => clock.pause()}
        onChange={(event) => clock.seek(clock.start + Number(event.target.value) * span)}
      />
      <span ref={readout} className="tabular min-w-24 text-right text-sm font-semibold" />
    </div>
  );
}

function DiagramFigure({ run }: { run: Run }) {
  const source = useRunSource(run.id);
  const [selected, setSelected] = useState<string | null>(null);
  if (source.isError) return <LoadError what="the diagram" error={source.error} onRetry={() => void source.refetch()} />;
  if (!source.data) return <Loading what="diagram" />;
  return (
    <div className="flex flex-col gap-2">
      <div className="relative h-[26rem] overflow-hidden rounded-lg border border-line bg-panel max-sm:h-80">
        <Diagram
          graph={source.data.graph}
          embedded
          selected={selected}
          onSelect={setSelected}
          label={`Stock and flow diagram of ${run.model_title}`}
        />
        {selected && (
          <Button size="sm" className="!absolute top-3 right-3 z-10" onClick={() => setSelected(null)}>
            <RotateCcw aria-hidden className="size-4" /> Show all
          </Button>
        )}
      </div>
    </div>
  );
}
