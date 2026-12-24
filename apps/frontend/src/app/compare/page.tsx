import type { Metadata } from "next";
import { Suspense } from "react";
import { ComparePage } from "@/components/compare/compare-page";
import { Loading } from "@/components/ui/feedback";

export const metadata: Metadata = { title: "Compare runs" };

export default function Compare() {
  // The choice of runs is in the address, which only the browser knows in a prerendered page.
  return (
    <Suspense fallback={<Loading what="comparison" className="flex-1" />}>
      <ComparePage />
    </Suspense>
  );
}
