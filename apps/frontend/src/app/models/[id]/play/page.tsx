import type { Metadata } from "next";
import { Suspense } from "react";
import { GamePage } from "@/components/game/game-page";
import { Loading } from "@/components/ui/feedback";

export const metadata: Metadata = { title: "Play" };

export default async function PlayPage({ params }: PageProps<"/models/[id]/play">) {
  const { id } = await params;
  return (
    <Suspense fallback={<Loading what="model" className="flex-1" />}>
      <GamePage key={id} id={decodeURIComponent(id)} />
    </Suspense>
  );
}
