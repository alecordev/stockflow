import type { Metadata } from "next";
import { NewModel } from "@/components/library/new-model";

export const metadata: Metadata = { title: "New model" };

export default function NewModelPage() {
  return <NewModel />;
}
