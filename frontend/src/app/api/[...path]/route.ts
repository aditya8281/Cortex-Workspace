import { NextRequest } from "next/server";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

/**
 * Same-origin proxy to the FastAPI backend.
 *
 * The backend URL is read on every request, not baked in at server start: the
 * launcher may move the backend to another port, and a dev server started
 * before that would keep proxying to a dead port (socket hang up on every
 * call). Reading it per request makes a port change take effect immediately.
 *
 * Streaming responses (SSE) are piped through without buffering.
 */
function backendUrl(): string {
  return process.env.CORTEX_BACKEND_URL || "http://localhost:8000";
}

/**
 * Candidates to try when the configured backend is unreachable. The launcher
 * may move the backend to another port, and the frontend must not go dead
 * because the port it was told about is stale.
 */
const FALLBACK_PORTS = [8000, 8001, 8002, 8003];

let cachedBackend: { url: string; at: number } | null = null;
const CACHE_MS = 60_000;

async function isAlive(url: string): Promise<boolean> {
  try {
    const res = await fetch(`${url}/api/v1/health/live`, {
      cache: "no-store",
      signal: AbortSignal.timeout(1500),
    });
    return res.ok;
  } catch {
    return false;
  }
}

/**
 * Resolve a reachable backend.
 *
 * The configured URL is trusted for a minute — probing it on every request
 * meant one extra /health/live call per API call, which is noise the backend
 * has to answer. A failed request invalidates the cache and the next one
 * re-resolves.
 */
async function resolveBackend(force = false): Promise<string> {
  const configured = backendUrl();
  if (!force && cachedBackend && Date.now() - cachedBackend.at < CACHE_MS) {
    return cachedBackend.url;
  }
  if (await isAlive(configured)) {
    cachedBackend = { url: configured, at: Date.now() };
    return configured;
  }
  for (const port of FALLBACK_PORTS) {
    const candidate = `http://localhost:${port}`;
    if (candidate === configured) continue;
    if (await isAlive(candidate)) {
      console.warn(`Backend at ${configured} is down — using ${candidate}`);
      cachedBackend = { url: candidate, at: Date.now() };
      return candidate;
    }
  }
  cachedBackend = { url: configured, at: Date.now() };
  return configured;
}

async function proxy(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const { path } = await ctx.params;
  const origin = await resolveBackend();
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
    const retryOrigin = await resolveBackend(true);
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
        cachedBackend = null;
        console.error(`Proxy failed to reach backend at ${retryOrigin}:`, retryErr);
        return new Response(
          JSON.stringify({
            detail: `Backend unavailable at ${retryOrigin}. Is the Cortex backend running?`,
          }),
          { status: 502, headers: { "Content-Type": "application/json" } },
        );
      }
    } else {
      cachedBackend = null;
      console.error(`Proxy failed to reach backend at ${target.origin}:`, err);
      return new Response(
        JSON.stringify({
          detail: `Backend unavailable at ${target.origin}. Is the Cortex backend running?`,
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
