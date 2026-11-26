import { NextRequest } from "next/server";

import { resolveBackendOrigin } from "@/shared/api/backendResolver";

export const dynamic = "force-dynamic";

/**
 * Proxies SSE stream from backend without Next.js rewrite buffering.
 *
 * The Next.js rewrite at /api/:path* buffers entire responses, breaking SSE.
 * This route handler lives at /sse/... (doesn't match the rewrite pattern)
 * and pipes the backend's ReadableStream through without buffering.
 *
 * Same-origin requests → cookies work → auth succeeds.
 * Server-side fetch → SameSite policy doesn't apply.
 *
 * The backend is resolved per request (not from a value baked in at server
 * start) so a launcher that moved the backend port does not break streaming.
 */
export async function GET(
  req: NextRequest,
  { params }: { params: Promise<{ id: string }> },
) {
  const { id } = await params;
  const backendUrl = `${await resolveBackendOrigin()}/api/v1/conversations/${id}/stream`;

  // Forward auth cookie + CSRF token from the original request
  const headers: Record<string, string> = {};
  const cookie = req.headers.get("cookie");
  if (cookie) headers["cookie"] = cookie;
  const csrf = req.headers.get("x-csrf-token");
  if (csrf) headers["x-csrf-token"] = csrf;

  const abortController = new AbortController();

  let response: Response;
  try {
    response = await fetch(backendUrl, {
      method: "GET",
      headers: {
        "Content-Type": "application/json",
        ...headers,
      },
      signal: abortController.signal,
    });
  } catch (err) {
    // Backend unreachable (not running, wrong port, restarting) — answer with
    // a clear gateway error instead of an unhandled route crash.
    console.error(`SSE proxy failed to reach backend at ${backendUrl}:`, err);
    return new Response(
      `Backend stream unavailable at ${backendUrl}. Is the Cortex backend running?`,
      { status: 502 },
    );
  }

  if (!response.ok) {
    return new Response(`Backend stream error: ${response.status}`, {
      status: response.status,
    });
  }

  const body = response.body;
  if (!body) {
    return new Response("No response body from backend", { status: 502 });
  }

  // When the client disconnects, cancel the backend fetch
  req.signal.addEventListener("abort", () => {
    abortController.abort();
  });

  return new Response(body, {
    status: 200,
    headers: {
      "Content-Type": "text/event-stream",
      "Cache-Control": "no-cache, no-transform",
      Connection: "keep-alive",
    },
  });
}
