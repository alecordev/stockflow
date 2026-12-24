"use client";

import { BarChart, LineChart, ScatterChart } from "echarts/charts";
import { DataZoomInsideComponent, GridComponent, MarkAreaComponent, MarkLineComponent, TooltipComponent } from "echarts/components";
import { init, use as register, type ECharts, type EChartsCoreOption } from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { useEffect, useRef } from "react";

register([
  LineChart,
  BarChart,
  ScatterChart,
  GridComponent,
  TooltipComponent,
  MarkAreaComponent,
  MarkLineComponent,
  DataZoomInsideComponent,
  CanvasRenderer,
]);

export type { ECharts, EChartsCoreOption };

/** Dates are placed by hand, so a zoomed axis needs new ones for its window. */
function followZoom(chart: ECharts, option: EChartsCoreOption): (() => void) | null {
  const { labelsBetween } = (option.xAxis ?? {}) as { labelsBetween?: (from: number, to: number) => object };
  if (!labelsBetween) return null;
  const relabel = () => {
    const [zoom] = (chart.getOption().dataZoom ?? []) as { startValue?: number; endValue?: number }[];
    if (zoom?.startValue === undefined || zoom.endValue === undefined) return;
    chart.setOption({ xAxis: { axisLabel: labelsBetween(zoom.startValue, zoom.endValue) } });
  };
  chart.on("datazoom", relabel);
  return relabel;
}

export function EChart({
  option,
  label,
  onReady,
  className = "h-64",
  height,
  morph = false,
}: {
  option: EChartsCoreOption;
  label: string;
  /** Called after every option change; may return a cleanup. */
  onReady?: (chart: ECharts) => void | (() => void);
  className?: string;
  /** Pixels, for charts whose height depends on their number of rows. */
  height?: number;
  /** Moves series with the same id to their new values instead of drawing the chart anew. */
  morph?: boolean;
}) {
  const host = useRef<HTMLDivElement>(null);
  const chart = useRef<ECharts | null>(null);

  useEffect(() => {
    const element = host.current!;
    const instance = init(element, null, { renderer: "canvas" });
    chart.current = instance;
    const observer = new ResizeObserver(() => instance.resize());
    observer.observe(element);
    return () => {
      observer.disconnect();
      instance.dispose();
      chart.current = null;
    };
  }, []);

  useEffect(() => {
    const instance = chart.current;
    if (!instance) return;
    instance.setOption(option, morph ? { replaceMerge: ["series"] } : { notMerge: true });
    const relabel = followZoom(instance, option);
    const cleanup = onReady?.(instance);
    return () => {
      cleanup?.();
      if (relabel && !instance.isDisposed()) instance.off("datazoom", relabel);
    };
  }, [option, onReady, morph]);

  return <div ref={host} role="img" aria-label={label} className={`w-full ${className}`} style={{ height }} />;
}
