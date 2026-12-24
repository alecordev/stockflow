"use client";

import { useEffect, useRef } from "react";
import { Button } from "./button";
import { Notice } from "./feedback";

export function ConfirmDialog({
  title,
  body,
  action,
  busy,
  error,
  keep = "Keep it",
  children,
  onConfirm,
  onClose,
}: {
  title: string;
  body: string;
  action: string;
  busy: boolean;
  error?: string | null;
  /** Label of the button that changes nothing. */
  keep?: string;
  children?: React.ReactNode;
  onConfirm: () => void;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  return (
    <dialog
      ref={dialog}
      onClose={onClose}
      aria-labelledby="confirm-title"
      className="m-auto w-[min(26rem,calc(100vw-2rem))] rounded-lg border border-line bg-panel p-5 text-ink"
    >
      <h2 id="confirm-title">{title}</h2>
      <p className="mt-2 text-muted">{body}</p>
      {children}
      {error && <Notice tone="bad" className="mt-3">{error}</Notice>}
      <div className="mt-5 flex justify-end gap-2">
        <Button onClick={() => dialog.current?.close()}>{keep}</Button>
        <Button variant="danger" disabled={busy} onClick={onConfirm}>
          {action}
        </Button>
      </div>
    </dialog>
  );
}
