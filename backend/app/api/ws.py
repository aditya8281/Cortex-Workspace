"""Demo WebSocket endpoint for manual development testing.

Usage:
  1. Obtain a valid JWT token from your local CORTEX instance.
  2. Connect via a WebSocket client (e.g., wscat, Postman):
     wscat -c ws://localhost:8000/ws/demo -H "sec-websocket-protocol: <token>"
  3. Send JSON messages with actions: "echo", "stream", or custom.

This endpoint is NOT used by any frontend page — it exists solely for
ad-hoc testing of the WebSocket infrastructure (auth, streaming, lifecycle).
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from backend.app.core.db import verify_ws_token
from backend.app.core.websocket import manager

logger = logging.getLogger(__name__)

# Max message size: 64KB (prevents OOM from large frames)
MAX_WS_MESSAGE_SIZE = 64 * 1024

router = APIRouter(tags=["demo-websocket"])


@router.websocket("/ws/demo")
async def websocket_demo(ws: WebSocket) -> None:
    # Accept token from sec-websocket-protocol header (preferred), query param (legacy), or cookie
    extracted_token = manager.extract_ws_token(ws)
    if not extracted_token:
        await ws.close(code=4001, reason="Missing authentication token")
        return
    try:
        await verify_ws_token(extracted_token)
    except Exception:
        await ws.close(code=4001, reason="Invalid token or account deleted")
        return

    # Accept only after successful authentication
    await ws.accept()
    await manager.register(ws, channel="demo")
    try:
        while True:
            raw = await asyncio.wait_for(ws.receive_text(), timeout=30.0)
            if len(raw) > MAX_WS_MESSAGE_SIZE:
                logger.warning("WS message too large (%d bytes), closing", len(raw))
                await ws.close(code=1009, reason="Message too large")
                return
            msg: dict[str, Any] = json.loads(raw)

            # Rate limit check (demo uses user_id=0 for unauthenticated demo)
            allowed, remaining = await manager.check_rate_limit(0)
            if not allowed:
                await manager.send(ws, {
                    "type": "error",
                    "code": "rate_limited",
                    "message": "Too many messages. Please slow down.",
                    "retry_after_seconds": 60,
                })
                continue

            action = msg.get("action", "echo")

            if action == "echo":
                await manager.send(ws, {"action": "echo", "data": msg.get("text", "")})

            elif action == "stream":
                text = msg.get("text", "Hello from Cortex!")
                words = text.split()
                if not words:
                    words = ["Hello", "from", "Cortex!"]
                for i, word in enumerate(words):
                    await asyncio.sleep(0.15)
                    await manager.send(
                        ws,
                        {
                            "action": "stream",
                            "chunk": word + (" " if i < len(words) - 1 else ""),
                            "index": i,
                            "done": False,
                        },
                    )
                await manager.send(ws, {"action": "stream", "chunk": "", "done": True})

            else:
                await manager.send(ws, {"action": "error", "message": f"Unknown action: {action}"})

    except WebSocketDisconnect:
        manager.disconnect(ws, channel="demo")
    except Exception:
        logger.exception("WebSocket demo error")
        manager.disconnect(ws, channel="demo")
