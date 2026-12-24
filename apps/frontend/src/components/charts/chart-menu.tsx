"use client";

import { Download } from "lucide-react";
import { urls } from "@/lib/api";
import { CHART_THEMES } from "@/lib/chart-theme";
import { useThemeName } from "@/lib/hooks";
import { Menu, menuItemClass } from "../ui/menu";
import type { ECharts } from "./echart";

/** Downloads of one chart. Charts defined in the model are rendered by the server, others here. */
export function ChartMenu({
  runId,
  chartId,
  title,
  chart,
}: {
  runId: string;
  chartId: string | null;
  title: string;
  chart: React.RefObject<ECharts | null>;
}) {
  const theme = useThemeName();
  const savePicture = () => {
    const instance = chart.current;
    if (!instance || instance.isDisposed()) return;
    const link = document.createElement("a");
    link.href = instance.getDataURL({ type: "png", pixelRatio: 2, backgroundColor: CHART_THEMES[theme].surface });
    link.download = `${title}.png`;
    link.click();
  };
  return (
    <Menu label={`Download chart: ${title}`} icon={<Download aria-hidden className="size-4" />} hideLabel>
      {chartId === null ? (
        <button type="button" className={menuItemClass} onClick={savePicture}>
          PNG image
        </button>
      ) : (
        <>
          <a className={menuItemClass} href={urls.chart(runId, chartId, "png", theme)} download>
            PNG image
          </a>
          <a className={menuItemClass} href={urls.chart(runId, chartId, "svg", theme)} download>
            SVG drawing
          </a>
          <a className={menuItemClass} href={urls.chart(runId, chartId, "html", theme)} target="_blank" rel="noreferrer">
            Interactive page
          </a>
        </>
      )}
    </Menu>
  );
}
