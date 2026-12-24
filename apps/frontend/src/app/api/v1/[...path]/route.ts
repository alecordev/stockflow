import type { NextRequest } from "next/server";

/**
 * Streams /api/v1/* to the backend. A route handler instead of a rewrite, because rewrites are
 * fixed at build time in standalone output and BACKEND_URL has to be read at run time.
 */
export const dynamic = "force-dynamic";

const HOP_BY_HOP = [
  "connection",
  "keep-alive",
  "proxy-authenticate",
  "proxy-authorization",
  "te",
  "trailer",
  "transfer-encoding",
  "upgrade",
  "host",
  "content-length",
  "expect",
];

async function forward(request: NextRequest): Promise<Response> {
  const backend = (process.env.BACKEND_URL || "http://localhost:8000").replace(/\/+$/, "");
  // The raw pathname keeps the caller's encoding; it always starts with /api/v1/.
  const target = `${backend}${request.nextUrl.pathname}${request.nextUrl.search}`;

  const headers = new Headers(request.headers);
  for (const name of HOP_BY_HOP) headers.delete(name);
  // fetch() decodes compressed bodies, so ask for plain ones and let Next compress for the browser.
  headers.set("accept-encoding", "identity");
  headers.set("x-forwarded-host", request.headers.get("host") ?? "");
  headers.set("x-forwarded-proto", request.nextUrl.protocol.replace(":", ""));

  const hasBody = request.method !== "GET" && request.method !== "HEAD" && request.body !== null;
  let upstream: Response;
  try {
    upstream = await fetch(target, {
      method: request.method,
      headers,
      body: hasBody ? request.body : undefined,
      redirect: "manual",
      cache: "no-store",
      signal: request.signal,
      ...(hasBody ? { duplex: "half" } : {}),
    } as RequestInit);
  } catch (cause) {
    if (request.signal.aborted) return new Response(null, { status: 499 });
    console.error(`Proxy request failed: ${request.method} ${request.nextUrl.pathname}`, cause);
    return Response.json(
      { detail: "The simulation service is not reachable. Check that the backend is running." },
      { status: 502 },
    );
  }

  const responseHeaders = new Headers(upstream.headers);
  for (const name of [...HOP_BY_HOP, "content-encoding"]) responseHeaders.delete(name);
  if (upstream.headers.get("content-type")?.startsWith("text/event-stream")) {
    // no-transform keeps compression middleware and proxies from buffering events.
    responseHeaders.set("cache-control", "no-cache, no-transform");
    responseHeaders.set("x-accel-buffering", "no");
  }
  return new Response(upstream.body, {
    status: upstream.status,
    statusText: upstream.statusText,
    headers: responseHeaders,
  });
}

export {
  forward as GET,
  forward as POST,
  forward as PUT,
  forward as PATCH,
  forward as DELETE,
  forward as HEAD,
};
