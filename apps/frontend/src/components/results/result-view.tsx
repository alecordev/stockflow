"use client";

import { useEffect, useMemo } from "react";
import type { ResultBase, Run, RunResult } from "@/lib/api";
import { useReducedMotion } from "@/lib/hooks";
import { PlaybackClock } from "@/lib/playback";
import { ResultCalendar } from "../charts/calendar";
import { Notice } from "../ui/feedback";
import { CalibrationSummary } from "./calibration-summary";
import { DiscoverView } from "./discover-view";
import { ForecastView } from "./forecast-view";
import { InformationView } from "./information-view";
import { OptimizationSummary } from "./optimization-summary";
import { PolicySummary } from "./policy-summary";
import { SensitivityView } from "./sensitivity-view";
import { TestView } from "./test-view";
import { TimeSeriesView } from "./time-series-view";
import { Transport } from "./transport";

function useClock(times: ResultBase["time"]["values"], autoPlay: boolean): PlaybackClock {
  const clock = useMemo(() => new PlaybackClock(times[0] ?? 0, times.at(-1) ?? 0), [times]);
  const reduced = useReducedMotion();
  useEffect(() => {
    clock.setReducedMotion(reduced);
  }, [clock, reduced]);
  useEffect(() => {
    if (autoPlay && !window.matchMedia("(prefers-reduced-motion: reduce)").matches) clock.play();
    return () => clock.pause();
  }, [clock, autoPlay]);
  return clock;
}

export function ResultView({ run, result, autoPlay }: { run: Run; result: RunResult; autoPlay: boolean }) {
  const clock = useClock(result.time.values, autoPlay);
  if (result.kind === "test") {
    return (
      <div className="flex-1 px-4 py-5 sm:px-6">
        <TestView run={run} result={result} />
      </div>
    );
  }
  // These answer in sentences and charts of their own; there is no simulation to play back.
  if (result.kind === "forecast" || result.kind === "discover" || result.kind === "information") {
    return (
      <ResultCalendar time={result.time}>
        <div className="flex flex-1 flex-col gap-6 px-4 py-5 sm:px-6">
          {result.kind === "forecast" && <ForecastView result={result} />}
          {result.kind === "discover" && <DiscoverView result={result} />}
          {result.kind === "information" && <InformationView result={result} />}
        </div>
      </ResultCalendar>
    );
  }
  if (result.time.values.length === 0) {
    return <Notice tone="warn" className="m-6">The run finished without any saved time points.</Notice>;
  }
  return (
    <ResultCalendar time={result.time}>
      <div className="flex flex-1 flex-col gap-5 px-4 py-5 sm:px-6">
        {result.kind === "sensitivity" && <SensitivityView result={result} clock={clock} />}
        {"datasets" in result && (
          <>
            {result.kind === "optimize" && <OptimizationSummary result={result} />}
            {result.kind === "calibrate" && <CalibrationSummary run={run} result={result} clock={clock} />}
            {result.kind === "policy" && <PolicySummary run={run} result={result} />}
            <TimeSeriesView run={run} result={result} clock={clock} />
          </>
        )}
      </div>
      <Transport clock={clock} unit={result.time.unit} />
    </ResultCalendar>
  );
}
