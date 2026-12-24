"use client";

import { useEffect, useMemo, useState } from "react";
import type { Dataset, Run, Series } from "@/lib/api";
import { useReducedMotion } from "@/lib/hooks";
import { matchSeries } from "@/lib/names";
import { sumSeries, type PlaybackClock } from "@/lib/playback";
import { useRunSource } from "@/lib/queries";
import { DiagramAnimator } from "../diagram/animator";
import { Diagram } from "../diagram/diagram";
import { Select } from "../ui/field";
import { LoadError, Loading } from "../ui/feedback";
import type { LoopEmphasis } from "./loop-dominance";

/** The model's diagram driven by one dataset of the run. */
export function PlaybackDiagram({
  run,
  times,
  datasets,
  clock,
  dataset,
  onShow,
  selected,
  onSelect,
  emphasis = null,
}: {
  run: Run;
  times: readonly number[];
  datasets: readonly Dataset[];
  clock: PlaybackClock;
  /** Dataset that drives the diagram. */
  dataset: Dataset | undefined;
  onShow: (name: string) => void;
  selected: string | null;
  onSelect: (id: string | null) => void;
  emphasis?: LoopEmphasis;
}) {
  const source = useRunSource(run.id);
  const graph = source.data?.graph;
  const [animator] = useState(() => new DiagramAnimator());
  const reduced = useReducedMotion();

  const series = useMemo(() => {
    const found = new Map<string, Series>();
    if (!graph || !dataset) return found;
    const available = Object.keys(dataset.series);
    for (const node of graph.nodes) {
      const names = matchSeries(node.id, available);
      const fixed = dataset.parameters[node.id];
      // A node may stand for a whole array. The total of its elements is meaningful for stocks and
      // flows, but not for auxiliaries such as fractions, which then show no number.
      const total = node.kind === "stock" || node.kind === "flow";
      if (names.length === 1 || (total && names.length > 1)) {
        found.set(node.id, sumSeries(names.map((name) => dataset.series[name]!)));
      } else if (names.length === 0 && node.kind === "constant" && fixed !== undefined) {
        found.set(node.id, times.map(() => fixed));
      }
    }
    return found;
  }, [graph, dataset, times]);
  const seriesIds = useMemo(() => new Set(series.keys()), [series]);

  useEffect(() => {
    animator.load(times, series);
  }, [animator, times, series]);
  useEffect(() => {
    animator.setReducedMotion(reduced);
  }, [animator, reduced]);
  useEffect(() => clock.onFrame(animator.frame), [clock, animator]);

  return (
    <section
      aria-label="Animated diagram"
      className="relative flex h-[52dvh] min-h-80 flex-col overflow-hidden rounded-lg border border-line bg-panel xl:h-full"
    >
      {source.isPending && <Loading what="diagram" className="flex-1" />}
      {source.isError && (
        <div className="p-4">
          <LoadError what="the diagram" error={source.error} onRetry={() => void source.refetch()} />
        </div>
      )}
      {datasets.length > 1 && dataset && (
        <label className="absolute left-3 top-3 z-10 flex items-center gap-2 text-sm">
          <span className="text-muted">Diagram shows</span>
          <Select className="!h-8 !w-auto" value={dataset.name} onChange={(event) => onShow(event.target.value)}>
            {datasets.map((item) => (
              <option key={item.name} value={item.name}>
                {item.title}
              </option>
            ))}
          </Select>
        </label>
      )}
      {graph && (
        <div className="min-h-0 flex-1">
          <Diagram
            graph={graph}
            animator={animator}
            seriesIds={seriesIds}
            selected={selected}
            onSelect={onSelect}
            loop={emphasis?.nodes ?? null}
            gentle={emphasis?.gentle ?? false}
            label={`Animated stock and flow diagram of ${run.model_title}`}
          />
        </div>
      )}
    </section>
  );
}
