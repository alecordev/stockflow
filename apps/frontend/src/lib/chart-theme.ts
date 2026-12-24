import type { ThemeName } from "./api";

/**
 * Chart colours. The categorical order is a colour-vision-safe sequence validated against both
 * panel surfaces: assign slots in order, never skip, sort or generate more.
 */
export type ChartTheme = {
  surface: string;
  ink: string;
  muted: string;
  grid: string;
  axis: string;
  series: readonly string[];
  /** One hue from the lowest to the highest value; the low end lies near the surface in both themes. */
  sequential: readonly string[];
  positive: string;
  negative: string;
};

export const CHART_THEMES: Record<ThemeName, ChartTheme> = {
  light: {
    surface: "#fbfdfd",
    ink: "#10252d",
    muted: "#4a6069",
    grid: "#e3eaec",
    axis: "#a9babf",
    series: ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"],
    sequential: ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"],
    positive: "#257de0",
    negative: "#ec4647",
  },
  dark: {
    surface: "#132831",
    ink: "#e4eef0",
    muted: "#9db3bb",
    grid: "#213a45",
    axis: "#456370",
    series: ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"],
    sequential: ["#0e3d7e", "#1757ac", "#2370cd", "#338ced", "#6aabf1", "#9dc8f7", "#cce3fd"],
    positive: "#338ced",
    negative: "#eb6263",
  },
};

export const MAX_SERIES = 8;
