from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from threading import Lock

from fastapi import FastAPI, Request, Response
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp

from backend.app.core.config import settings
from backend.app.core.redis import redis_cache

logger = logging.getLogger(__name__)

# Credential endpoints get a strict brute-force bucket. Read-only auth
# endpoints (/me bootstrap, /check-username) get their own bucket so they
# cannot exhaust the login budget, and so normal page navigation
# (one /me per load) never locks the user out of their own session.
AUTH_CREDENTIAL_PATHS = (
    "/api/v1/auth/login",
    "/api/v1/auth/register",
    "/api/v1/auth/refresh",
    "/api/v1/auth/logout",
)
AUTH_READ_PATHS = (
    "/api/v1/auth/me",
    "/api/v1/auth/check-username",
    "/api/v1/auth/ws-token",
)

# In-memory fallback for when Redis is down
_fallback_store: dict[str, dict] = {}
_fallback_lock = Lock()


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Global rate limiting middleware using Redis sliding window.

    Falls back to in-memory tracking when Redis is unavailable.
    Configured via ``RATE_LIMIT_REQUESTS`` and ``RATE_LIMIT_WINDOW_SECONDS``
    environment variables (see ``backend.app.core.config.Settings``).
    """

    def __init__(self, app: ASGIApp, max_requests: int | None = None, window: int | None = None):
        super().__init__(app)
        self.max_requests = max_requests or settings.RATE_LIMIT_REQUESTS
        self.window = window or settings.RATE_LIMIT_WINDOW_SECONDS

    async def dispatch(self, request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        if not settings.RATE_LIMIT_ENABLED:
            return await call_next(request)
        # BaseHTTPMiddleware breaks WebSocket upgrades — bypass early
        if request.scope.get("type") == "websocket":
            return await call_next(request)
        if request.url.path.startswith(("/api/v1/health", "/api/v1/system/health", "/metrics")):
            return await call_next(request)

        is_auth_endpoint = request.url.path.startswith("/api/v1/auth")
        client_ip = request.client.host if request.client else "unknown"

        if request.url.path in AUTH_CREDENTIAL_PATHS:
            bucket, max_req = "cred", min(self.max_requests, 10)
        elif request.url.path in AUTH_READ_PATHS:
            bucket, max_req = "read", self.max_requests
        elif is_auth_endpoint:
            bucket, max_req = "auth", min(self.max_requests, 10)
        else:
            bucket, max_req = "api", self.max_requests

        key = f"ratelimit:{bucket}:{client_ip}"

        try:
            current = await redis_cache.get(key) or {"count": 0, "window_start": time.time()}
            if time.time() - current["window_start"] > self.window:
                current = {"count": 0, "window_start": time.time()}
            current["count"] += 1
            await redis_cache.set(key, current, expire_seconds=self.window)

            if current["count"] > max_req:
                return Response(status_code=429, content="Rate limit exceeded")
        except Exception as e:
            logger.warning("Rate limiter Redis failure, using in-memory fallback: %s", e)
            # In-memory fallback
            now = time.time()
            with _fallback_lock:
                entry = _fallback_store.get(key, {"count": 0, "window_start": now})
                if now - entry["window_start"] > self.window:
                    entry = {"count": 0, "window_start": now}
                entry["count"] += 1
                _fallback_store[key] = entry
                if entry["count"] > max_req:
                    return Response(status_code=429, content="Rate limit exceeded")

        return await call_next(request)


def setup_rate_limiting(app: FastAPI) -> None:
    if not settings.RATE_LIMIT_ENABLED:
        return
    app.add_middleware(RateLimitMiddleware)
