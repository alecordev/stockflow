import type { ForecastResult, Score } from "./api";
import { formatNumber, formatPercent, plural } from "./format";

/** Below this number of points no verdict is given: one point more or less would change it. */
export const FEW_POINTS = 10;

/** Chance of at most `hits` successes in `count` tries that each succeed with probability `share`. */
export function binomialAtMost(hits: number, count: number, share: number): number {
  let term = (1 - share) ** count;
  let sum = term;
  for (let index = 0; index < hits; index += 1) {
    term *= ((count - index) / (index + 1)) * (share / (1 - share));
    sum += term;
  }
  return Math.min(1, sum);
}

export type Calibre = "narrow" | "wide" | "fits";

/**
 * Whether the bands are as wide as they should be, given that few points scatter much by chance.
 * Neighbouring points are not independent, so this is lenient on purpose.
 */
export function bandCalibre({ points, coverage_50, coverage_90 }: Pick<Score, "points" | "coverage_50" | "coverage_90">): Calibre {
  const inner = Math.round(coverage_50 * points);
  const outer = Math.round(coverage_90 * points);
  if (binomialAtMost(outer, points, 0.9) < 0.02) return "narrow";
  // Every point inside the 90% band is normal; that most are inside the 50% band is not.
  if (inner > 0 && 1 - binomialAtMost(inner - 1, points, 0.5) < 0.02) return "wide";
  return "fits";
}

/** "31% better than assuming no change" */
export function skillText(skill: number | null): string {
  if (skill === null || !Number.isFinite(skill)) return "Not comparable: the measurements did not change";
  if (Math.abs(skill) < 0.02) return "As good as assuming no change";
  if (skill > 0) return `${formatPercent(skill)} better than assuming no change`;
  if (skill > -1) return `${formatPercent(-skill)} worse than assuming no change`;
  return `Errors ${formatNumber(1 - skill, 2)} times as large as when assuming no change`;
}

export function coverageText(band: 50 | 90, coverage: number): string {
  return `${band}% bands held ${formatPercent(coverage)} of the points`;
}

export function biasText(bias: number, unit: string): string {
  if (bias === 0) return "Neither too high nor too low";
  return `${formatNumber(Math.abs(bias))}${unit ? ` ${unit}` : ""} too ${bias > 0 ? "high" : "low"} on average`;
}

export type Verdict = { tone: "good" | "warn" | "bad" | "info"; title: string; text: string };

/** One honest answer to "can I trust its predictions?" */
export function forecastVerdict({ checks, scores }: Pick<ForecastResult, "checks" | "scores">, label: (id: string) => string): Verdict {
  if (scores.length === 0) {
    return {
      tone: "info",
      title: "Nothing to compare the forecasts with",
      text: "No measurement lies after the cutoffs. Choose earlier cutoffs, or a longer forecast.",
    };
  }
  const unsettled = checks.filter((check) => !check.converged).length;
  if (unsettled > 0) {
    return {
      tone: "warn",
      title: "Do not judge the model by this yet",
      text: `The calibration did not settle in ${unsettled} of ${plural(checks.length, "check")}. Give it more samples in the model and check again.`,
    };
  }
  const beaten = scores.filter(({ score }) => score.skill !== null && score.skill < 0.02);
  const narrow = scores.filter(({ score }) => bandCalibre(score) === "narrow");
  const wide = scores.filter(({ score }) => bandCalibre(score) === "wide");
  const names = (list: typeof scores) => [...new Set(list.map((item) => label(item.variable)))].join(", ");
  const fewest = Math.min(...scores.map(({ score }) => score.points));
  if (fewest < FEW_POINTS) {
    const lean =
      beaten.length === scores.length
        ? "So far it does not beat assuming no change."
        : beaten.length > 0
          ? `So far it beats assuming no change, but not for ${names(beaten)}.`
          : "So far it beats assuming no change.";
    return {
      tone: "info",
      title: "Too few points for a verdict",
      text: `Only ${plural(fewest, "hidden measurement")} could be compared${scores.length > 1 ? " for some variables" : ""}. ${lean} Earlier or more cutoffs give more points.`,
    };
  }
  if (beaten.length === scores.length) {
    return {
      tone: "bad",
      title: "The model did not predict these data",
      text: "Assuming that nothing changes would have been as good or better. Use the model to explain, not to forecast.",
    };
  }
  if (beaten.length > 0 || narrow.length > 0) {
    const parts = [
      beaten.length > 0 ? `It is no better than assuming no change for ${names(beaten)}.` : "",
      narrow.length > 0 ? `Its bands are too narrow for ${names(narrow)}: expect larger surprises than they show.` : "",
    ];
    return { tone: "warn", title: "The forecasts help, with reservations", text: parts.filter(Boolean).join(" ") };
  }
  return {
    tone: "good",
    title: "The model would have predicted these data",
    text:
      wide.length > 0
        ? `It beats assuming no change. Its bands are wider than needed for ${names(wide)}, so it is surer than it says.`
        : "It beats assuming no change, and its bands hold about as many points as they should.",
  };
}
