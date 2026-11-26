/**
 * Server-side backend discovery.
 *
 * The launcher may move the backend to another port, and the frontend dev
 * server may still be running with the previous CORTEX_BACKEND_URL baked
 * into its environment. Resolving the backend per request keeps every
 * server-side path (REST proxy, SSE stream, WebSocket handshake info)
 * pointed at a backend that is actually alive AND able to reach its
 * database.
 */

export const FALLBACK_PORTS = [8000, 8001, 8002, 8003];

const PROBE_TIMEOUT_MS = 1500;

/**
 * A backend is usable only when it can reach its database.
 *
 * /health/live answers 200 even when the database is down — probing that
 * endpoint latched the proxy onto a broken backend and every proxied
 * request came back as 500. /health/ready returns 503 until the database
 * answers, so it is the correct signal.
 */
export async function isBackendReady(url: string): Promise<boolean> {
  try {
    const res = await fetch(`${url}/api/v1/health/ready`, {
      cache: "no-store",
      signal: AbortSignal.timeout(PROBE_TIMEOUT_MS),
    });
    return res.ok;
  } catch {
    return false;
  }
}

export function configuredBackendUrl(): string {
  return process.env.CORTEX_BACKEND_URL || "http://localhost:8000";
}

/**
 * Resolve a reachable backend origin.
 *
 * The configured URL is trusted for a minute — probing it on every request
 * meant one extra /health/ready call per API call, which is noise the
 * backend has to answer. A failed request invalidates the cache and the
 * next one re-resolves.
 */
export async function resolveBackendOrigin(force = false): Promise<string> {
  const configured = configuredBackendUrl();

  if (!force && cachedBackend && Date.now() - cachedBackend.at < CACHE_MS) {
    return cachedBackend.url;
  }
  if (await isBackendReady(configured)) {
    cachedBackend = { url: configured, at: Date.now() };
    return configured;
  }
  for (const port of FALLBACK_PORTS) {
    const candidate = `http://localhost:${port}`;
    if (candidate === configured) continue;
    if (await isBackendReady(candidate)) {
      console.warn(`Backend at ${configured} is down — using ${candidate}`);
      cachedBackend = { url: candidate, at: Date.now() };
      return candidate;
    }
  }
  cachedBackend = { url: configured, at: Date.now() };
  return configured;
}

let cachedBackend: { url: string; at: number } | null = null;
const CACHE_MS = 60_000;

/** Drop the cached backend (called after a failed request). */
export function invalidateBackendCache(): void {
  cachedBackend = null;
}

/** Extract the scheme+host of a backend URL, e.g. "http://localhost:8000". */
export function backendOrigin(url: string): string {
  try {
    return new URL(url).origin;
  } catch {
    return url;
  }
}
