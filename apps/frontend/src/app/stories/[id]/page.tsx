import type { Metadata } from "next";
import { StoryPage } from "@/components/stories/story-page";

export const metadata: Metadata = { title: "Story" };

export default async function Story({ params }: PageProps<"/stories/[id]">) {
  const { id } = await params;
  return <StoryPage key={id} id={decodeURIComponent(id)} />;
}
