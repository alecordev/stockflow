import type { Metadata } from "next";
import { ImportModel } from "@/components/library/import-model";

export const metadata: Metadata = { title: "Import a model" };

export default function ImportPage() {
  return <ImportModel />;
}
