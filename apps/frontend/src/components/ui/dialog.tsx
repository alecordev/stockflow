"use client";

import { X } from "lucide-react";
import { useEffect, useId, useRef } from "react";
import { Button } from "./button";

/** A window for a small task. Escape and the button in its corner close it without a change. */
export function Dialog({
  title,
  onClose,
  className = "w-[min(30rem,calc(100vw-2rem))]",
  children,
}: {
  title: string;
  onClose: () => void;
  className?: string;
  children: React.ReactNode;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const id = useId();
  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  return (
    <dialog
      ref={dialog}
      onClose={onClose}
      aria-labelledby={id}
      className={`m-auto max-h-[calc(100dvh-2rem)] overflow-y-auto rounded-lg border border-line bg-panel p-5 text-ink ${className}`}
    >
      <header className="mb-4 flex items-start gap-3">
        <h2 id={id} className="mr-auto pt-1">
          {title}
        </h2>
        <Button variant="quiet" size="icon" className="size-8" aria-label="Close" title="Close" onClick={() => dialog.current?.close()}>
          <X aria-hidden className="size-4" />
        </Button>
      </header>
      {children}
    </dialog>
  );
}
