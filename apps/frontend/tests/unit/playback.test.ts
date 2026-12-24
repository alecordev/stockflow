import { describe, expect, it, vi } from "vitest";
import {
  BASE_DURATION,
  levelExtent,
  levelOf,
  locate,
  PlaybackClock,
  sample,
  strengthOf,
  sumSeries,
} from "@/lib/playback";

describe("locate and sample", () => {
  const times = [0, 1, 3, 10];

  it("finds the interval on an uneven time axis", () => {
    expect(locate(times, 2)).toEqual({ index: 1, fraction: 0.5 });
    expect(locate(times, 3)).toEqual({ index: 2, fraction: 0 });
  });

  it("clamps outside the axis and accepts an empty one", () => {
    expect(locate(times, -5)).toEqual({ index: 0, fraction: 0 });
    expect(locate(times, 50)).toEqual({ index: 3, fraction: 0 });
    expect(locate([], 1)).toEqual({ index: 0, fraction: 0 });
  });

  it("interpolates and bridges missing values", () => {
    expect(sample([0, 10, 20], { index: 1, fraction: 0.25 })).toBe(12.5);
    expect(sample([null, 10], { index: 0, fraction: 0.5 })).toBe(10);
    expect(sample([4, null], { index: 0, fraction: 0.5 })).toBe(4);
    expect(sample([null, null], { index: 0, fraction: 0.5 })).toBeNull();
  });
});

describe("levels and strengths", () => {
  it("measures levels from zero", () => {
    const extent = levelExtent([50, 100, null, 80]);
    expect(extent).toEqual({ min: 0, max: 100 });
    expect(levelOf(50, extent)).toBe(0.5);
    expect(levelOf(null, extent)).toBe(0);
  });

  it("handles negative and constant zero series", () => {
    expect(levelOf(0, levelExtent([-10, 10]))).toBe(0.5);
    expect(levelOf(0, levelExtent([0, 0]))).toBe(0);
  });

  it("keeps the direction of a flow", () => {
    const extent = levelExtent([-20, 10]);
    expect(strengthOf(-20, extent)).toBe(-1);
    expect(strengthOf(10, extent)).toBe(0.5);
  });

  it("adds array elements", () => {
    expect(sumSeries([[1, null, null], [2, 3, null]])).toEqual([3, 3, null]);
  });
});

describe("PlaybackClock", () => {
  it("starts at the end, so that a finished run shows complete charts", () => {
    expect(new PlaybackClock(0, 28).time).toBe(28);
  });

  it("covers the run in the base duration and scales with speed", () => {
    const clock = new PlaybackClock(0, 28);
    clock.seek(0);
    clock.advance(BASE_DURATION / 2);
    expect(clock.time).toBeCloseTo(14);
    clock.setSpeed(2);
    clock.advance(BASE_DURATION / 8);
    expect(clock.time).toBeCloseTo(21);
  });

  it("stops at the end", () => {
    const clock = new PlaybackClock(5, 10);
    clock.seek(9.9);
    clock.advance(60);
    expect(clock.time).toBe(10);
    expect(clock.getState().playing).toBe(false);
  });

  it("notifies listeners at once and on every change until they leave", () => {
    const clock = new PlaybackClock(0, 10);
    const listener = vi.fn();
    const leave = clock.onFrame(listener);
    expect(listener).toHaveBeenLastCalledWith(10, 0);
    clock.seek(-3);
    expect(listener).toHaveBeenLastCalledWith(0, 0);
    leave();
    clock.seek(5);
    expect(listener).toHaveBeenCalledTimes(2);
  });

  it("moves in discrete steps with reduced motion", () => {
    const clock = new PlaybackClock(0, 28);
    clock.setReducedMotion(true);
    clock.seek(0);
    clock.advance(0.1);
    expect(clock.time).toBe(0);
    clock.advance(0.5);
    expect(clock.time).toBeCloseTo(1.2);
  });
});
