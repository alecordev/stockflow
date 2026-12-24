import type { Metadata } from "next";
import { StoryPage } from "@/components/stories/story-page";

export const metadata: Metadata = { title: "Edit story" };

export default async function EditStory({ params }: PageProps<"/stories/[id]/edit">) {
  const { id } = await params;
  return <StoryPage key={id} id={decodeURIComponent(id)} edit />;
}
