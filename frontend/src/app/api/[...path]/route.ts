import { NextRequest } from "next/server";

import {
  backendOrigin,
  invalidateBackendCache,
  resolveBackendOrigin,
} from "@/shared/api/backendResolver";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

/**
 * Same-origin proxy to the FastAPI backend.
 *
 * The backend URL is resolved on every request (cached for a minute), not
 * baked in at server start: the launcher may move the backend to another
 * port, and a dev server started before that would keep proxying to a dead
 * port (socket hang up on every call).
 *
 * Streaming responses (SSE) are piped through without buffering.
 */
async function proxy(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const { path } = await ctx.params;
  const origin = await resolveBackendOrigin();
  const target = new URL(
    `${origin}/api/${path.join("/")}${req.nextUrl.search}`,
  );

  const headers = new Headers(req.headers);
  headers.delete("host");
  headers.delete("content-length");
  headers.delete("accept-encoding");

  const hasBody = req.method !== "GET" && req.method !== "HEAD";

  let response: Response;
  try {
    response = await fetch(target, {
      method: req.method,
      headers,
      body: hasBody ? await req.arrayBuffer() : undefined,
      redirect: "manual",
      cache: "no-store",
    });
  } catch (err) {
    // The backend may have moved or died — re-resolve once and retry.
    console.warn(`Proxy could not reach ${target.origin}, re-resolving…`);
    const retryOrigin = await resolveBackendOrigin(true);
    if (retryOrigin !== origin) {
      try {
        response = await fetch(
          new URL(`${retryOrigin}/api/${path.join("/")}${req.nextUrl.search}`),
          {
            method: req.method,
            headers,
            body: hasBody ? await req.arrayBuffer() : undefined,
            redirect: "manual",
            cache: "no-store",
          },
        );
      } catch (retryErr) {
        invalidateBackendCache();
        console.error(`Proxy failed to reach backend at ${retryOrigin}:`, retryErr);
        return new Response(
          JSON.stringify({
            detail: `Backend unavailable at ${backendOrigin(retryOrigin)}. Is the Cortex backend running?`,
          }),
          { status: 502, headers: { "Content-Type": "application/json" } },
        );
      }
    } else {
      invalidateBackendCache();
      console.error(`Proxy failed to reach backend at ${target.origin}:`, err);
      return new Response(
        JSON.stringify({
          detail: `Backend unavailable at ${backendOrigin(target.origin)}. Is the Cortex backend running?`,
        }),
        { status: 502, headers: { "Content-Type": "application/json" } },
      );
    }
  }

  const outHeaders = new Headers();
  response.headers.forEach((value, key) => {
    if (key === "content-encoding" || key === "content-length") return;
    outHeaders.append(key, value);
  });
  // Set-Cookie can repeat — forward every value.
  const cookies = response.headers.getSetCookie?.() ?? [];
  if (cookies.length) {
    outHeaders.delete("set-cookie");
    cookies.forEach((c) => outHeaders.append("set-cookie", c));
  }
  outHeaders.set("Cache-Control", "no-store");

  return new Response(response.body, {
    status: response.status,
    statusText: response.statusText,
    headers: outHeaders,
  });
}

export const GET = proxy;
export const POST = proxy;
export const PUT = proxy;
export const PATCH = proxy;
export const DELETE = proxy;
export const HEAD = proxy;
export const OPTIONS = proxy;
