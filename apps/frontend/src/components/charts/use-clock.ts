"use client";

import { useEffect, useSyncExternalStore } from "react";
import type { ClockState, FrameListener, PlaybackClock } from "@/lib/playback";

const STILL: ClockState = { playing: false, speed: 1 };
const nothing = () => () => {};

export function useClockState(clock: PlaybackClock | null): ClockState {
  return useSyncExternalStore(clock?.subscribe ?? nothing, clock?.getState ?? (() => STILL), () => STILL);
}

/** Runs a DOM-mutating listener on every playback frame. Pass a stable (memoised) listener. */
export function useFrame(clock: PlaybackClock | null, listener: FrameListener): void {
  useEffect(() => clock?.onFrame(listener), [clock, listener]);
}
