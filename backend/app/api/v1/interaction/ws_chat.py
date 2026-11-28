"""WebSocket endpoint for chat typing indicators and presence."""

from __future__ import annotations

import asyncio
import json
import logging

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect

from backend.app.core.db import verify_ws_token
from backend.app.core.websocket import manager

logger = logging.getLogger(__name__)

# Max message size: 64KB (prevents OOM from large frames)
MAX_WS_MESSAGE_SIZE = 64 * 1024

router = APIRouter(tags=["interaction-websocket"])


@router.websocket("/ws/chat")
async def chat_ws(ws: WebSocket, token: str = Query(None)):
    """Chat WebSocket — receives typing events, broadcasts to conversation channel.

    Client sends:
      {"action": "typing", "conversation_id": 123}
      {"action": "stop_typing", "conversation_id": 123}

    Server broadcasts to all OTHER connections on the same conversation channel:
      {"type": "typing", "conversation_id": 123, "user_id": 456}
      {"type": "stop_typing", "conversation_id": 123, "user_id": 456}
    """
    # Verify token BEFORE accepting — prevents unauthenticated connections
    extracted_token = manager.extract_ws_token(ws, token)
    if not extracted_token:
        await ws.close(code=4001, reason="Authentication required")
        return
    try:
        user_id = await verify_ws_token(extracted_token)
    except Exception:
        await ws.close(code=4001, reason="Invalid token or account deleted")
        return

    uid = int(user_id)
    # Accept only after successful authentication
    await ws.accept()
    await manager.register(ws, channel="chat", user_id=uid)

    # Track which conversations this connection has joined
    joined_channels: set[str] = set()

    try:
        while True:
            raw = await asyncio.wait_for(ws.receive_text(), timeout=30.0)
            if len(raw) > MAX_WS_MESSAGE_SIZE:
                logger.warning("WS message too large (%d bytes), closing", len(raw))
                await ws.close(code=1009, reason="Message too large")
                return
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue

            # Rate limit check
            allowed, remaining = await manager.check_rate_limit(uid)
            if not allowed:
                await manager.send(ws, {
                    "type": "error",
                    "code": "rate_limited",
                    "message": "Too many messages. Please slow down.",
                    "retry_after_seconds": 60,
                })
                continue

            action = msg.get("action")
            conv_id = msg.get("conversation_id")

            if action == "join" and conv_id is not None:
                channel = f"chat:{conv_id}"
                if channel not in joined_channels:
                    manager.active.setdefault(channel, set()).add(ws)
                    joined_channels.add(channel)

            elif action == "leave" and conv_id is not None:
                channel = f"chat:{conv_id}"
                manager.active.get(channel, set()).discard(ws)
                joined_channels.discard(channel)

            elif action in ("typing", "stop_typing") and conv_id is not None:
                channel = f"chat:{conv_id}"
                broadcast = {
                    "type": action,
                    "conversation_id": conv_id,
                    "user_id": uid,
                }
                # Send to everyone on this conversation channel EXCEPT the sender
                for other_ws in list(manager.active.get(channel, set())):
                    if other_ws is not ws:
                        try:
                            await manager.send(other_ws, broadcast)
                        except Exception:
                            manager.active.get(channel, set()).discard(other_ws)

            elif action == "ping":
                await manager.send(ws, {"type": "pong"})

    except WebSocketDisconnect:
        pass
    except Exception:
        logger.exception("WebSocket chat error")
    finally:
        # Clean up from all joined channels
        for channel in joined_channels:
            manager.active.get(channel, set()).discard(ws)
        manager.disconnect(ws, channel="chat", user_id=uid)
