import type { Metadata } from "next";
import { DataPage } from "@/components/data/data-page";

export const metadata: Metadata = { title: "Add measurements" };

export default async function ModelDataPage({ params }: PageProps<"/models/[id]/data">) {
  const { id } = await params;
  return <DataPage key={id} id={decodeURIComponent(id)} />;
}
