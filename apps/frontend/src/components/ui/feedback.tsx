import { CircleAlert, Info, TriangleAlert } from "lucide-react";
import { ApiError, errorMessage } from "@/lib/api";
import { Button } from "./button";
import { IssueList } from "./issue-list";

type Tone = "bad" | "warn" | "info";
const TONES: Record<Tone, { box: string; icon: string; Icon: typeof Info }> = {
  bad: { box: "bg-bad-soft border-bad/40", icon: "text-bad", Icon: CircleAlert },
  warn: { box: "bg-warn-soft border-warn/40", icon: "text-warn", Icon: TriangleAlert },
  info: { box: "bg-sunken border-line", icon: "text-water", Icon: Info },
};

export function Notice({
  tone,
  children,
  className = "",
}: {
  tone: Tone;
  children: React.ReactNode;
  className?: string;
}) {
  const { box, icon, Icon } = TONES[tone];
  return (
    <div role={tone === "bad" ? "alert" : undefined} className={`flex gap-2.5 rounded-md border px-3 py-2.5 text-sm ${box} ${className}`}>
      <Icon aria-hidden className={`mt-0.5 size-4 shrink-0 ${icon}`} />
      <div className="min-w-0 flex-1 wrap-anywhere">{children}</div>
    </div>
  );
}

/** A failed action, with every problem that the server found. */
export function ErrorNotice({
  title,
  error,
  className,
  children,
}: {
  title: string;
  error: unknown;
  className?: string;
  children?: React.ReactNode;
}) {
  return (
    <Notice tone="bad" className={className}>
      <p className="font-semibold">{title}</p>
      {error instanceof ApiError && error.issues.length > 0 ? <IssueList issues={error.issues} /> : errorMessage(error)}
      {children}
    </Notice>
  );
}

export function LoadError({ what, error, onRetry }: { what: string; error: unknown; onRetry: () => void }) {
  return (
    <Notice tone="bad" className="max-w-2xl">
      <p className="font-semibold">Could not load {what}</p>
      <p>{errorMessage(error)}</p>
      <Button size="sm" className="mt-3" onClick={onRetry}>
        Try again
      </Button>
    </Notice>
  );
}

export function Loading({ what, className = "" }: { what: string; className?: string }) {
  return (
    <div role="status" className={`flex items-center justify-center gap-3 p-10 text-muted ${className}`}>
      <span aria-hidden className="relative h-6 w-6 overflow-hidden rounded-[3px] border-2 border-line-strong">
        <span className="absolute inset-x-0 bottom-0 h-1/2 animate-pulse bg-water" />
      </span>
      Loading {what}
    </div>
  );
}

export function Empty({ title, children }: { title: string; children?: React.ReactNode }) {
  return (
    <div className="flex flex-col items-start gap-3 rounded-lg border border-dashed border-line-strong p-8">
      <h2>{title}</h2>
      {children}
    </div>
  );
}
