"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { ConfirmDialog } from "./confirm-dialog";

/** The part of the Navigation API used here; TypeScript does not know it in every version. */
type NavigateEvent = Event & { navigationType: string; destination: { key: string } };
type Navigation = EventTarget & { traverseTo: (key: string) => { finished: Promise<unknown> } };

/** Asks before a link, the back button or closing the tab throws away changes. */
export function LeaveGuard({ active, what }: { active: boolean; what: string }) {
  const router = useRouter();
  const [leave, setLeave] = useState<{ go: () => void } | null>(null);
  const allowed = useRef(false);
  useEffect(() => {
    if (!active) return;
    allowed.current = false;
    const onUnload = (event: BeforeUnloadEvent) => {
      if (!allowed.current) event.preventDefault();
    };
    const onClick = (event: MouseEvent) => {
      if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      const link = (event.target as Element).closest<HTMLAnchorElement>("a[href]");
      if (!link || link.target === "_blank" || link.hasAttribute("download")) return;
      const url = new URL(link.href);
      if (url.origin !== window.location.origin || (url.pathname === window.location.pathname && url.search === window.location.search)) return;
      // Before React sees the click, so that the link does not navigate.
      event.preventDefault();
      event.stopPropagation();
      setLeave({ go: () => router.push(url.pathname + url.search + url.hash) });
    };
    const navigation = (window as { navigation?: Navigation }).navigation;
    const onNavigate = (raw: Event) => {
      const event = raw as NavigateEvent;
      if (allowed.current || event.navigationType !== "traverse" || !event.cancelable) return;
      event.preventDefault();
      setLeave({ go: () => void navigation?.traverseTo(event.destination.key) });
    };
    window.addEventListener("beforeunload", onUnload);
    window.addEventListener("click", onClick, { capture: true });
    navigation?.addEventListener("navigate", onNavigate);
    return () => {
      window.removeEventListener("beforeunload", onUnload);
      window.removeEventListener("click", onClick, { capture: true });
      navigation?.removeEventListener("navigate", onNavigate);
    };
  }, [active, router]);
  return (
    leave && (
      <ConfirmDialog
        title="Leave without saving?"
        body={`Your changes to ${what} are lost.`}
        action="Leave"
        keep="Stay here"
        busy={false}
        onConfirm={() => {
          allowed.current = true;
          leave.go();
        }}
        onClose={() => setLeave(null)}
      />
    )
  );
}
