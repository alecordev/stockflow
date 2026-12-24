import type { Metadata } from "next";
import { Workspace } from "@/components/workspace/workspace";
import { readIntent, readPreset } from "@/lib/run-settings";

export const metadata: Metadata = { title: "Model" };

export default async function ModelPage({ params, searchParams }: PageProps<"/models/[id]">) {
  const { id } = await params;
  const { set, run, data } = await searchParams;
  return (
    <Workspace
      key={id}
      id={decodeURIComponent(id)}
      preset={readPreset(typeof set === "string" ? set : null)}
      intent={readIntent(run, data)}
    />
  );
}
