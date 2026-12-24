import { describe, expect, it } from "vitest";
import type { Equilibrium } from "@/lib/api";
import { barsOf, startRange } from "@/lib/causes";
import { dominancePhases, dominanceOrder, planLoops } from "@/lib/dominance";
import { describeStability } from "@/lib/equilibrium";

const cause = (id: string, contribution: number) => ({ id, label: id, before: 0, after: 1, contribution });

describe("bars of causes", () => {
  it("shares one scale and zero line, with the rest at the end", () => {
    const { bars, zero } = barsOf({
      variable: "x", from: 0, to: 1, before: 10, after: 12, causes: [cause("a", -1), cause("b", 3), cause("c", 0)], other: 0.5,
    });
    expect(bars.map((bar) => bar.id)).toEqual(["b", "a", null]);
    expect(zero).toBe(25);
    expect(bars[0]).toMatchObject({ left: 25, width: 75 });
    expect(bars[1]).toMatchObject({ left: 0, width: 25 });
  });

  it("does not present rounding errors as causes", () => {
    const answer = { variable: "x", from: 0, to: 1, before: 0, after: 5, causes: [cause("a", 5)], other: 1e-12 };
    expect(barsOf(answer).bars).toHaveLength(1);
    expect(barsOf({ ...answer, after: 0, causes: [cause("a", 0)], other: 0 })).toEqual({ bars: [], zero: 0 });
  });

  it("starts with the stretch up to the largest departure", () => {
    expect(startRange([0, 1, 2, 3], [5, 9, 1, 0.5])).toEqual({ from: 0, to: 3 });
    expect(startRange([0, 1, 2], [5, 9, 6])).toEqual({ from: 0, to: 1 });
    expect(startRange([0, 1, 2], [5, 5, 5])).toEqual({ from: 0, to: 2 });
  });
});

describe("the story of the loops", () => {
  const loop = (id: string, polarity: "R" | "B", scores: number[]) => ({ id, nodes: [id], polarity, scores, share: 0.5 });
  const tell = (first: number[], second: number[]) => {
    const times = first.map((_, index) => index);
    const { shown } = planLoops({ time: { unit: "year", values: times }, loops: [loop("a", "R", first), loop("b", "B", second)], complete: true });
    return dominanceOrder(dominancePhases(shown, times), String, "year");
  };
  it("names the leader of each phase", () => {
    expect(tell([0.9, 0.8, 0.2], [-0.1, -0.2, -0.8])).toBe("R1 leads until 2, and finally B1 (time in year).");
    expect(tell([0.9, 0.9], [-0.1, -0.1])).toBe("R1 leads the whole time.");
    expect(tell([0, 0], [0, 0])).toMatch(/stands still/);
  });
});

describe("stability in words", () => {
  const point: Equilibrium = { values: {}, stability: "stable", oscillating: true, period: 12.5, eigenvalues: [], exact: null };
  it("says what happens after a push, and how long a cycle takes", () => {
    expect(describeStability(point, "year").text).toMatch(/less each time\. One cycle takes about 12\.5 year\./);
    expect(describeStability({ ...point, stability: "neutral" }, "").title).toBe("Endless cycle");
    expect(describeStability({ ...point, stability: "saddle", period: null }, "").text).not.toMatch(/cycle/);
  });
});
