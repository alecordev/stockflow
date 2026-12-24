"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { ActiveRuns } from "./active-runs";
import { ThemeToggle } from "./theme-toggle";

const LINKS = [
  { href: "/", label: "Models", match: /^\/($|models)/ },
  { href: "/runs", label: "Runs", match: /^\/(runs|compare)/ },
  { href: "/stories", label: "Stories", match: /^\/stories/ },
];

export function AppHeader() {
  const path = usePathname();
  return (
    <header className="border-b border-line bg-panel">
      <div className="flex h-14 items-center gap-2 px-4 sm:gap-6 sm:px-6">
        <Link href="/" className="flex items-center gap-2.5 text-lg font-bold tracking-tight" aria-label="Stockflow home">
          <Mark />
          <span className="hidden [font-stretch:118%] sm:inline">Stockflow</span>
        </Link>
        <nav aria-label="Main" className="flex h-full gap-1">
          {LINKS.map(({ href, label, match }) => {
            const current = match.test(path);
            return (
              <Link
                key={href}
                href={href}
                aria-current={current ? "page" : undefined}
                className={`flex h-full items-center border-b-2 px-2 font-semibold sm:px-3 ${current ? "border-ink text-ink" : "border-transparent text-muted hover:text-ink"}`}
              >
                {label}
              </Link>
            );
          })}
        </nav>
        <div className="ml-auto flex items-center gap-2">
          <ActiveRuns />
          <ThemeToggle />
        </div>
      </div>
    </header>
  );
}

/** A stock with its level: the product's own notation. */
function Mark() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden className="size-6">
      <path d="M3 13c3-2.200 6-2.200 9 0s6 2.200 9 0v8H3z" className="fill-water" />
      <rect x="2.500" y="2.500" width="19" height="19" rx="2" fill="none" stroke="currentColor" strokeWidth="2.200" />
    </svg>
  );
}
