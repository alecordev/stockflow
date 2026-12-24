"use client";

import { ChevronDown } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { buttonClass } from "./button";

/** Disclosure with links and buttons; closes on Escape, on outside press and after a choice. */
export function Menu({
  label,
  icon,
  size = "md",
  hideLabel = false,
  children,
}: {
  label: string;
  icon?: React.ReactNode;
  size?: "md" | "sm";
  hideLabel?: boolean;
  children: React.ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    const onPointer = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setOpen(false);
      trigger.current?.focus();
    };
    document.addEventListener("pointerdown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <div ref={root} className="relative">
      <button
        ref={trigger}
        type="button"
        aria-expanded={open}
        aria-label={hideLabel ? label : undefined}
        title={hideLabel ? label : undefined}
        onClick={() => setOpen((value) => !value)}
        className={hideLabel ? buttonClass("quiet", "icon", "size-8") : buttonClass("secondary", size)}
      >
        {icon}
        {!hideLabel && label}
        {!hideLabel && <ChevronDown aria-hidden className="size-4" />}
      </button>
      {open && (
        <div
          onClick={() => setOpen(false)}
          className="absolute right-0 top-full z-40 mt-1 flex min-w-52 flex-col rounded-md border border-line-strong bg-panel p-1 shadow-lg shadow-black/15"
        >
          {children}
        </div>
      )}
    </div>
  );
}

export const menuItemClass =
  "flex w-full items-center gap-2 rounded-[4px] px-3 py-2 text-left text-sm text-ink hover:bg-ink/8";
