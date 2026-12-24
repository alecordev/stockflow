export const dynamic = "force-dynamic";

/** Liveness of this service only; the backend has its own health endpoint. */
export function GET() {
  return Response.json({ status: "ok" });
}
