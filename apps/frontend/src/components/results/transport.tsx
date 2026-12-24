"use client";

import { Pause, Play } from "lucide-react";
import { useCallback, useEffect, useRef } from "react";
import { formatDate } from "@/lib/dates";
import { formatNumber } from "@/lib/format";
import { SPEEDS, type PlaybackClock } from "@/lib/playback";
import { useCalendar } from "../charts/calendar";
import { useClockState, useFrame } from "../charts/use-clock";
import { Button } from "../ui/button";
import { Select } from "../ui/field";

const STEPS = 1000;

/** Playback controls. The slider and the readout are written on every frame, outside React. */
export function Transport({ clock, unit }: { clock: PlaybackClock; unit: string }) {
  const { playing, speed } = useClockState(clock);
  const calendar = useCalendar();
  const slider = useRef<HTMLInputElement>(null);
  const readout = useRef<HTMLSpanElement>(null);
  const span = clock.stop - clock.start;

  // Hours would flicker by during a long run, so they show only when it lasts some days.
  const hours = calendar !== null && calendar.stampAt(clock.stop) - calendar.stampAt(clock.start) < 5 * 86_400_000;
  const write = useCallback(
    (time: number) => (calendar ? formatDate(calendar.stampAt(time), hours) : formatNumber(time)),
    [calendar, hours],
  );

  const frame = useCallback(
    (time: number) => {
      const share = span > 0 ? (time - clock.start) / span : 1;
      const text = write(time);
      if (slider.current) {
        slider.current.value = String(share * STEPS);
        slider.current.style.setProperty("--fill", `${share * 100}%`);
        slider.current.setAttribute("aria-valuetext", calendar ? text : `${text} ${unit}`);
      }
      if (readout.current) readout.current.textContent = text;
    },
    [clock, span, unit, calendar, write],
  );
  useFrame(clock, frame);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== " " || event.ctrlKey || event.metaKey || event.altKey) return;
      const target = event.target as HTMLElement;
      if (target.closest("button, a, input:not([type=range]), select, textarea, summary, [role=region], .react-flow__node")) return;
      event.preventDefault();
      clock.toggle();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [clock]);

  return (
    <div
      role="group"
      aria-label="Playback"
      className="sticky bottom-0 z-30 flex items-center gap-3 border-t border-line bg-panel px-4 py-2.5 sm:gap-4 sm:px-6"
    >
      <Button
        variant="primary"
        size="icon"
        className="!size-11 !rounded-full"
        aria-label={playing ? "Pause" : "Play the simulation"}
        title={playing ? "Pause (space)" : "Play (space)"}
        onClick={() => clock.toggle()}
      >
        {playing ? <Pause aria-hidden className="size-5" /> : <Play aria-hidden className="size-5 translate-x-px" />}
      </Button>
      <input
        ref={slider}
        type="range"
        className="slider min-w-0 flex-1"
        aria-label="Time"
        min={0}
        max={STEPS}
        step={STEPS / 200}
        defaultValue={STEPS}
        onPointerDown={() => clock.pause()}
        onChange={(event) => clock.seek(clock.start + (Number(event.target.value) / STEPS) * span)}
      />
      <p className="text-right text-sm leading-tight whitespace-nowrap">
        <span ref={readout} className="tabular inline-block min-w-[6ch] font-bold sm:text-lg" />
        <span className="block text-muted">
          of {write(clock.stop)} {!calendar && unit}
        </span>
      </p>
      <Select
        aria-label="Speed"
        className="!w-[4.75rem]"
        value={speed}
        onChange={(event) => clock.setSpeed(Number(event.target.value))}
      >
        {SPEEDS.map((value) => (
          <option key={value} value={value}>
            {value}×
          </option>
        ))}
      </Select>
    </div>
  );
}
