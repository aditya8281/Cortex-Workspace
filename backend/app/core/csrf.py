"""CSRF protection via double-submit cookie pattern.

Sets a ``cortex_csrf`` cookie on the FIRST GET response (not on every GET,
to avoid race conditions from parallel requests overwriting the token).
State-changing requests (POST, PUT, DELETE, PATCH) must include
the token in an ``X-CSRF-Token`` header matching the cookie value.

Endpoints under ``/api/v1/auth/``, ``/api/v1/health/``, ``/metrics``,
``/ws``, and ``/api/v1/ws`` are exempt.
"""

from __future__ import annotations

import secrets
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp

from backend.app.core.config import settings

CSRF_COOKIE_NAME = "cortex_csrf"
CSRF_HEADER_NAME = "x-csrf-token"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS", "TRACE"}
EXEMPT_PREFIXES = ("/api/v1/auth/", "/api/v1/health/", "/api/v1/system/health/", "/metrics", "/ws", "/api/v1/ws")


class CSRFMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: ASGIApp):
        super().__init__(app)

    async def dispatch(self, request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        # BaseHTTPMiddleware breaks WebSocket upgrades — bypass early
        if request.scope.get("type") == "websocket":
            return await call_next(request)

        # Safe methods always issue the CSRF cookie when missing — even on
        # exempt paths. Exemption only skips *validation*; without the cookie
        # a client that starts on an auth endpoint has no token to send and
        # its first state-changing request fails with 403.
        if request.method in SAFE_METHODS:
            response = await call_next(request)
            # Only set CSRF cookie if not already present — prevents race
            # conditions where parallel GETs overwrite each other's token.
            if not request.cookies.get(CSRF_COOKIE_NAME):
                token = secrets.token_urlsafe(32)
                response.set_cookie(
                    key=CSRF_COOKIE_NAME,
                    value=token,
                    httponly=False,
                    samesite="lax",
                    secure=settings.ENV not in ("development", "test"),
                    path="/",
                    max_age=3600,
                )
            return response

        if any(request.url.path.startswith(p) for p in EXEMPT_PREFIXES):
            return await call_next(request)

        # Requests with a Bearer token are API calls, not browser form submissions
        auth = request.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            return await call_next(request)

        csrf_cookie = request.cookies.get(CSRF_COOKIE_NAME)
        csrf_header = request.headers.get(CSRF_HEADER_NAME)
        if not csrf_cookie or not csrf_header or csrf_cookie != csrf_header:
            return Response(status_code=403, content="CSRF validation failed")
        return await call_next(request)


def setup_csrf_protection(app: FastAPI) -> None:
    app.add_middleware(CSRFMiddleware)
