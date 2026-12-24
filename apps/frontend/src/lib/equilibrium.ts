import type { Equilibrium } from "./api";
import { formatNumber } from "./format";

/** What happens near a point of balance, in words that need no theory. */
export function describeStability(point: Equilibrium, timeUnit: string): { title: string; text: string } {
  const unit = timeUnit ? ` ${timeUnit}` : "";
  const cycle = point.period === null ? "" : ` One cycle takes about ${formatNumber(point.period, 3)}${unit}.`;
  switch (point.stability) {
    case "stable":
      return point.oscillating
        ? { title: "Stable, with oscillation", text: `After a small push the model swings back to this point, less each time.${cycle}` }
        : { title: "Stable", text: "After a small push the model returns to this point." };
    case "unstable":
      return point.oscillating
        ? { title: "Unstable, with oscillation", text: `After a small push the model swings away from this point, more each time.${cycle}` }
        : { title: "Unstable", text: "After the smallest push the model moves away from this point for good." };
    case "saddle":
      return {
        title: "Saddle point",
        text: "The model approaches this point from some directions and leaves it in others. In practice it does not stay here.",
      };
    case "neutral":
      return point.oscillating
        ? { title: "Endless cycle", text: `After a push the model circles around this point; the swings neither grow nor fade.${cycle}` }
        : { title: "Neutral", text: "Near this point the linear analysis cannot tell whether a push fades or grows." };
  }
}
