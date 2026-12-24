"use client";

import { useCallback, useRef } from "react";
import type { PlaybackClock } from "@/lib/playback";
import { PLOT } from "./options";
import { useFrame } from "./use-clock";

export type TimeWindow = { from: number; to: number };

/**
 * Covers the part of a time chart after the current moment. Moving one element with a transform
 * is what makes charts follow playback at full frame rate without being redrawn.
 */
export function Veil({ clock, view }: { clock: PlaybackClock; view: TimeWindow }) {
  const cover = useRef<HTMLDivElement>(null);
  const frame = useCallback(
    (time: number) => {
      const share = (time - view.from) / (view.to - view.from || 1);
      const element = cover.current;
      if (!element) return;
      element.style.transform = `translateX(${(Math.min(1, Math.max(0, share)) * 100).toFixed(3)}%)`;
      element.style.visibility = share >= 1 ? "hidden" : "visible";
    },
    [view],
  );
  useFrame(clock, frame);
  return (
    <div aria-hidden className="pointer-events-none absolute overflow-hidden" style={{ ...PLOT }}>
      <div ref={cover} className="absolute inset-0 border-l-2 border-dye bg-panel/88" />
    </div>
  );
}
