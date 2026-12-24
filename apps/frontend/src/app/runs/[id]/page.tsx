import type { Metadata } from "next";
import { RunView } from "@/components/results/run-view";

export const metadata: Metadata = { title: "Run" };

export default async function RunPage({ params }: PageProps<"/runs/[id]">) {
  const { id } = await params;
  return <RunView key={id} id={decodeURIComponent(id)} />;
}
