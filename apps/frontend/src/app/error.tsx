"use client";

import { Button } from "@/components/ui/button";

export default function ErrorPage({ reset }: { error: Error; reset: () => void }) {
  return (
    <div className="mx-auto flex w-full max-w-2xl flex-col items-start gap-4 px-4 py-16">
      <h1>This view stopped working</h1>
      <p className="text-muted">An error occurred while drawing it. Your saved models and runs are not affected.</p>
      <Button onClick={reset}>Draw it again</Button>
    </div>
  );
}
