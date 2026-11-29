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

// Increased probe timeout to handle slow database connections during startup
const PROBE_TIMEOUT_MS = 5000;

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
    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), PROBE_TIMEOUT_MS);
    try {
      // Force IPv4 by using 127.0.0.1 instead of localhost
      const ipv4Url = url.replace(/^http:\/\/localhost:/, 'http://127.0.0.1:');
      const res = await fetch(`${ipv4Url}/api/v1/health/ready`, {
        cache: "no-store",
        signal: controller.signal,
      });
      return res.ok;
    } finally {
      clearTimeout(timeoutId);
    }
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
  // All fallbacks failed - don't cache a potentially wrong URL
  // Return the configured URL but don't cache it so we retry next time
  console.error(`All backend ports failed, returning configured URL without caching: ${configured}`);
  return configured;
}

let cachedBackend: { url: string; at: number } | null = null;
// Reduced cache TTL from 60s to 10s for faster backend port discovery
const CACHE_MS = 10_000;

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
