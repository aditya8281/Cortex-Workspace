import { NextResponse } from "next/server";

import { backendOrigin, resolveBackendOrigin } from "@/shared/api/backendResolver";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

/**
 * Runtime backend configuration for the browser.
 *
 * The browser needs an absolute URL for WebSocket connections (Next.js
 * cannot proxy them). NEXT_PUBLIC_CORTEX_BACKEND_URL is inlined into the
 * bundle at compile time, so a frontend dev server that survived a backend
 * port change would keep dialling the dead port. This endpoint resolves the
 * live backend per request instead.
 */
export async function GET() {
  const url = await resolveBackendOrigin();
  return NextResponse.json(
    { backendOrigin: backendOrigin(url) },
    { headers: { "Cache-Control": "no-store" } },
  );
}
