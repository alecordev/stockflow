import type { Series } from "./api";

/** Position of a time inside a sorted time axis: the sample before it and the fraction past it. */
export function locate(times: readonly number[], time: number): { index: number; fraction: number } {
  const last = times.length - 1;
  if (last < 0 || time <= times[0]!) return { index: 0, fraction: 0 };
  if (time >= times[last]!) return { index: last, fraction: 0 };
  let low = 0;
  let high = last;
  while (high - low > 1) {
    const middle = (low + high) >> 1;
    if (times[middle]! <= time) low = middle;
    else high = middle;
  }
  const span = times[high]! - times[low]!;
  return { index: low, fraction: span > 0 ? (time - times[low]!) / span : 0 };
}

/** Linear interpolation; a missing neighbour yields the known one, two missing yield null. */
export function sample(values: Series, at: { index: number; fraction: number }): number | null {
  const before = values[at.index] ?? null;
  if (at.fraction === 0) return before;
  const after = values[at.index + 1] ?? null;
  if (before === null) return after;
  if (after === null) return before;
  return before + (after - before) * at.fraction;
}

export type Extent = { min: number; max: number };

/** Range that always contains zero, so that a tank's level can be read as a quantity. */
export function levelExtent(values: Series): Extent {
  let min = 0;
  let max = 0;
  for (const value of values) {
    if (value === null || !Number.isFinite(value)) continue;
    if (value < min) min = value;
    if (value > max) max = value;
  }
  return { min, max };
}

/** Fill level 0..1 of a value in its extent. */
export function levelOf(value: number | null, extent: Extent): number {
  const span = extent.max - extent.min;
  if (value === null || span <= 0) return 0;
  return Math.min(1, Math.max(0, (value - extent.min) / span));
}

/** Signed strength -1..1 of a flow relative to its own largest magnitude. */
export function strengthOf(value: number | null, extent: Extent): number {
  const peak = Math.max(Math.abs(extent.min), Math.abs(extent.max));
  if (value === null || peak === 0) return 0;
  return Math.min(1, Math.max(-1, value / peak));
}

/** Element-wise sum, used when a diagram shows one node for a whole array. */
export function sumSeries(series: readonly Series[]): Series {
  const [first] = series;
  if (!first) return [];
  if (series.length === 1) return first;
  return first.map((_, index) => {
    let total: number | null = null;
    for (const values of series) {
      const value = values[index];
      if (value !== null && value !== undefined) total = (total ?? 0) + value;
    }
    return total;
  });
}

export const SPEEDS = [0.25, 0.5, 1, 2, 4] as const;
/** Seconds that a whole run takes at speed 1. */
export const BASE_DURATION = 14;
/** With reduced motion the clock moves in this many discrete jumps instead of gliding. */
const REDUCED_STEPS = 28;

export type ClockState = { playing: boolean; speed: number };
export type FrameListener = (time: number, elapsedSeconds: number) => void;

/**
 * The playback clock. Frame listeners are called on every animation frame and mutate the DOM
 * themselves; only `playing` and `speed` are React state (through subscribe/getState).
 */
export class PlaybackClock {
  readonly start: number;
  readonly stop: number;
  time: number;
  private reducedMotion = false;
  private state: ClockState = { playing: false, speed: 1 };
  private frameListeners = new Set<FrameListener>();
  private stateListeners = new Set<() => void>();
  private frame: number | null = null;
  private previous = 0;
  private pending = 0;

  constructor(start: number, stop: number) {
    this.start = start;
    this.stop = stop;
    this.time = stop;
  }

  getState = (): ClockState => this.state;

  subscribe = (listener: () => void): (() => void) => {
    this.stateListeners.add(listener);
    return () => this.stateListeners.delete(listener);
  };

  onFrame(listener: FrameListener): () => void {
    this.frameListeners.add(listener);
    listener(this.time, 0);
    return () => this.frameListeners.delete(listener);
  }

  seek(time: number): void {
    this.time = Math.min(this.stop, Math.max(this.start, time));
    this.emit(0);
  }

  setReducedMotion(reduced: boolean): void {
    this.reducedMotion = reduced;
  }

  setSpeed(speed: number): void {
    this.setState({ ...this.state, speed });
  }

  play(): void {
    if (this.state.playing || this.stop <= this.start) return;
    if (this.time >= this.stop) this.seek(this.start);
    this.setState({ ...this.state, playing: true });
    this.previous = performance.now();
    this.pending = 0;
    this.frame = requestAnimationFrame(this.tick);
  }

  pause(): void {
    if (this.frame !== null) cancelAnimationFrame(this.frame);
    this.frame = null;
    if (this.state.playing) this.setState({ ...this.state, playing: false });
  }

  toggle(): void {
    if (this.state.playing) this.pause();
    else this.play();
  }

  /** Moves the clock by real seconds; exposed so that it can be tested without a browser. */
  advance(seconds: number): void {
    const rate = ((this.stop - this.start) / BASE_DURATION) * this.state.speed;
    let delta = rate * seconds;
    if (this.reducedMotion) {
      this.pending += delta;
      const step = (this.stop - this.start) / REDUCED_STEPS;
      if (this.pending < step) return;
      delta = this.pending;
      this.pending = 0;
    }
    this.time = Math.min(this.stop, this.time + delta);
    this.emit(seconds);
    if (this.time >= this.stop) this.pause();
  }

  private tick = (now: number): void => {
    // A background tab pauses frames; the cap avoids a jump when it returns.
    const seconds = Math.min(0.1, (now - this.previous) / 1000);
    this.previous = now;
    this.frame = requestAnimationFrame(this.tick);
    this.advance(seconds);
  };

  private emit(elapsed: number): void {
    for (const listener of this.frameListeners) listener(this.time, elapsed);
  }

  private setState(next: ClockState): void {
    this.state = next;
    for (const listener of this.stateListeners) listener();
  }
}
