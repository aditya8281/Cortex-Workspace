from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import defaultdict
from typing import Any

from fastapi import WebSocket
from starlette.websockets import WebSocketDisconnect

from backend.app.core.config import settings

logger = logging.getLogger(__name__)

MAX_CONNECTIONS_PER_CHANNEL = settings.WS_MAX_CONNECTIONS_PER_CHANNEL
MAX_CONNECTIONS_PER_USER = settings.WS_MAX_CONNECTIONS_PER_USER
MAX_MESSAGE_SIZE = 65536  # 64KB

# WebSocket message rate limiting config
WS_MAX_MESSAGES_PER_MINUTE = 60
WS_MAX_MESSAGES_PER_HOUR = 1000


class TokenBucketRateLimiter:
    """Token bucket rate limiter for WebSocket messages per user."""

    def __init__(
        self,
        max_per_minute: int = WS_MAX_MESSAGES_PER_MINUTE,
        max_per_hour: int = WS_MAX_MESSAGES_PER_HOUR,
    ):
        self.max_per_minute = max_per_minute
        self.max_per_hour = max_per_hour
        self._minute_buckets: dict[int, dict] = defaultdict(lambda: {
            "tokens": max_per_minute,
            "last_refill": time.monotonic(),
        })
        self._hour_buckets: dict[int, dict] = defaultdict(lambda: {
            "tokens": max_per_hour,
            "last_refill": time.monotonic(),
        })
        self._lock = asyncio.Lock()

    async def _refill_minute(self, user_id: int, bucket: dict) -> None:
        now = time.monotonic()
        elapsed = now - bucket["last_refill"]
        if elapsed >= 60.0:
            bucket["tokens"] = self.max_per_minute
            bucket["last_refill"] = now

    async def _refill_hour(self, user_id: int, bucket: dict) -> None:
        now = time.monotonic()
        elapsed = now - bucket["last_refill"]
        if elapsed >= 3600.0:
            bucket["tokens"] = self.max_per_hour
            bucket["last_refill"] = now

    async def consume(self, user_id: int, tokens: int = 1) -> bool:
        """Try to consume tokens for a user. Returns True if allowed, False if rate limited."""
        async with self._lock:
            # Check minute rate limit
            minute_bucket = self._minute_buckets[user_id]
            await self._refill_minute(user_id, minute_bucket)
            if minute_bucket["tokens"] < tokens:
                return False
            minute_bucket["tokens"] -= tokens

            # Check hour rate limit
            hour_bucket = self._hour_buckets[user_id]
            await self._refill_hour(user_id, hour_bucket)
            if hour_bucket["tokens"] < tokens:
                # Restore minute bucket since we can't fulfill
                minute_bucket["tokens"] += tokens
                return False
            hour_bucket["tokens"] -= tokens
            return True

    def get_remaining(self, user_id: int) -> tuple[int, int]:
        """Get remaining requests for minute and hour buckets."""
        minute_bucket = self._minute_buckets.get(user_id, {"tokens": self.max_per_minute})
        hour_bucket = self._hour_buckets.get(user_id, {"tokens": self.max_per_hour})
        return (minute_bucket["tokens"], hour_bucket["tokens"])


class ConnectionManager:
    """Manage WebSocket connections and broadcast messages."""

    @staticmethod
    def extract_ws_token(ws: WebSocket, token: str | None = None) -> str | None:
        """Extract JWT from query param, sec-websocket-protocol header, or cookie."""
        if token:
            return token
        protocols = ws.headers.get("sec-websocket-protocol", "")
        if protocols:
            return protocols.split(",")[0].strip() if "," in protocols else protocols.strip()
        return ws.cookies.get("cortex_access")

    def __init__(self) -> None:
        self.active: dict[str, set[WebSocket]] = {}
        self._user_connections: dict[int, set[WebSocket]] = {}
        self._rate_limiter = TokenBucketRateLimiter()

    async def connect(self, ws: WebSocket, channel: str = "default", user_id: int | None = None) -> None:
        """Accept a new WebSocket connection and register it with the manager."""
        channel_conns = self.active.get(channel, set())
        if len(channel_conns) >= MAX_CONNECTIONS_PER_CHANNEL:
            await ws.close(code=1013, reason="Too many connections")
            logger.warning("WebSocket connection rejected: channel '%s' full", channel)
            return

        if user_id is not None:
            user_conns = self._user_connections.get(user_id, set())
            if len(user_conns) >= MAX_CONNECTIONS_PER_USER:
                await ws.close(code=1013, reason="Too many connections for user")
                logger.warning("WebSocket connection rejected: user %d exceeded limit", user_id)
                return

        await ws.accept()
        self._do_register(ws, channel, user_id)

    async def register(self, ws: WebSocket, channel: str = "default", user_id: int | None = None) -> None:
        """Register an already-accepted WebSocket without calling ws.accept() again.

        Use this with the accept-first pattern (accept → verify → register).
        """
        channel_conns = self.active.get(channel, set())
        if len(channel_conns) >= MAX_CONNECTIONS_PER_CHANNEL:
            await ws.close(code=1013, reason="Too many connections")
            logger.warning("WebSocket registration rejected: channel '%s' full", channel)
            return

        if user_id is not None:
            user_conns = self._user_connections.get(user_id, set())
            if len(user_conns) >= MAX_CONNECTIONS_PER_USER:
                await ws.close(code=1013, reason="Too many connections for user")
                logger.warning("WebSocket registration rejected: user %d exceeded limit", user_id)
                return

        self._do_register(ws, channel, user_id)

    def _do_register(self, ws: WebSocket, channel: str, user_id: int | None = None) -> None:
        """Internal: add a WebSocket to the tracking sets (accept must already have happened)."""
        self.active.setdefault(channel, set()).add(ws)
        if user_id is not None:
            self._user_connections.setdefault(user_id, set()).add(ws)
        logger.info("WebSocket registered on channel '%s' (%d active)", channel, len(self.active[channel]))

    def disconnect(self, ws: WebSocket, channel: str = "default", user_id: int | None = None) -> None:
        self.active.get(channel, set()).discard(ws)
        if user_id is not None:
            conns = self._user_connections.get(user_id, set())
            conns.discard(ws)
            if not conns:
                self._user_connections.pop(user_id, None)
        logger.info("WebSocket disconnected from channel '%s'", channel)

    async def check_rate_limit(self, user_id: int, tokens: int = 1) -> tuple[bool, tuple[int, int]]:
        """Check if user has exceeded WebSocket message rate limits.

        Returns:
            (allowed, (remaining_minute, remaining_hour))
        """
        allowed = await self._rate_limiter.consume(user_id, tokens)
        remaining = self._rate_limiter.get_remaining(user_id)
        return allowed, remaining

    async def check_disconnected(self, ws: WebSocket) -> bool:
        """Probe if client has disconnected without waiting for a message.

        FastAPI/Starlette queues received frames. If client sent a close frame
        (or the TCP socket died), receive() raises WebSocketDisconnect immediately.
        We use a minimal timeout to allow the event loop to process any pending
        close frames — if nothing is queued it raises TimeoutError (expected).
        Any other disconnect error means the client is gone.

        Call this periodically in push-only loops to detect stale connections.
        """
        try:
            # Use a minimal timeout to allow event loop to process pending close frames
            data = await asyncio.wait_for(ws.receive(), timeout=0.01)
            # If we get here the client actually sent something
            return isinstance(data, dict) and data.get("type") in ("websocket.disconnect",)
        except asyncio.TimeoutError:
            return False  # nothing queued — still alive
        except WebSocketDisconnect:
            return True
        except Exception:
            return True

    async def send(self, ws: WebSocket, data: dict[str, Any]) -> None:
        try:
            text = json.dumps(data)
            if len(text) > MAX_MESSAGE_SIZE:
                logger.warning("WebSocket message too large (%d bytes), dropping", len(text))
                return
            await ws.send_text(text)
        except WebSocketDisconnect:
            raise
        except Exception:
            logger.exception("Failed to send WebSocket message")

    async def broadcast(self, channel: str, data: dict[str, Any]) -> None:
        text = json.dumps(data)
        if len(text) > MAX_MESSAGE_SIZE:
            logger.warning("WebSocket broadcast message too large (%d bytes), dropping", len(text))
            return
        dead: list[WebSocket] = []
        for ws in self.active.get(channel, set()):
            try:
                await ws.send_text(text)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws, channel)


manager = ConnectionManager()
