"use client";

import katex from "katex";
import "katex/dist/katex.min.css";
import { useEffect, useRef } from "react";

/** Typeset LaTeX. `trust: false` keeps text from model files from adding links or styles. */
export function Formula({ latex, display = false, className = "" }: { latex: string; display?: boolean; className?: string }) {
  const host = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    katex.render(latex, host.current!, {
      displayMode: display,
      fleqn: true,
      trust: false,
      throwOnError: false,
      strict: "ignore",
      errorColor: "var(--bad)",
      maxExpand: 200,
    });
  }, [latex, display]);
  return <span ref={host} className={`formula ${display ? "block overflow-x-auto overflow-y-hidden" : ""} ${className}`} />;
}
