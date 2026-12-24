import { describe, expect, it } from "vitest";
import { addPoint, axisTicks, curveOf, movePoint, plotRange, readPoints } from "@/lib/table";

const points = [[0, 1], [2, 5], [4, 5]] as const;

describe("table functions", () => {
  it("keeps points in order while they are moved or added", () => {
    expect(movePoint(points, 1, [9, 7])).toEqual([[0, 1], [4, 7], [4, 5]]);
    expect(movePoint(points, 0, [-3, 0])[0]).toEqual([-3, 0]);
    expect(addPoint(points, [3, 0])).toEqual({ points: [[0, 1], [2, 5], [3, 0], [4, 5]], index: 2 });
    expect(addPoint(points, [9, 0]).index).toBe(3);
  });

  it("draws the curve that the engine computes", () => {
    expect(curveOf(points, "linear", [-1, 6])).toEqual([[-1, 1], ...points, [6, 5]]);
    expect(curveOf(points, "extrapolate", [-1, 6])[0]).toEqual([-1, -1]);
    expect(curveOf(points, "hold", [0, 4])).toEqual([[0, 1], [0, 1], [2, 1], [2, 5], [4, 5], [4, 5], [4, 5]]);
  });

  it("reads points and finds round axis values", () => {
    expect(readPoints([[1, 2], ["a", 3], 4])).toEqual([[1, 2]]);
    expect(axisTicks([-0.16, 2.16])).toEqual([0, 1, 2]);
    expect(axisTicks([0, 1])).toEqual([0, 0.5, 1]);
    const flat = plotRange([[1, 3]]);
    expect(flat.y[0]).toBeLessThan(3);
    expect(flat.x[1]).toBeGreaterThan(1);
  });
});
