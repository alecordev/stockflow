import { ButtonLink } from "@/components/ui/button";

export default function NotFound() {
  return (
    <div className="mx-auto flex w-full max-w-2xl flex-col items-start gap-4 px-4 py-16">
      <h1>This page does not exist</h1>
      <p className="text-muted">The address may be mistyped, or the model or run was deleted.</p>
      <ButtonLink href="/">Open the model library</ButtonLink>
    </div>
  );
}
