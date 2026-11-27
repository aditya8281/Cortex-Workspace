"""WebSocket authentication tests — all WS endpoints reject unauthenticated connections."""

import pytest

from backend.app.core.security import create_access_token


def _make_token(user_id: int = 1) -> str:
    return create_access_token({"sub": str(user_id)})


from starlette.websockets import WebSocketDisconnect


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/ws/system",
        "/api/v1/ws/agents",
        "/api/v1/ws/chat",
        "/api/v1/ws/models",
        "/api/v1/ws/notifications",
        "/ws/demo",
    ],
)
def test_ws_rejects_no_token(client, path: str):
    """Every WS endpoint must reject connections with no token."""
    # When token is missing, server closes with code 4001 before accept
    with pytest.raises(WebSocketDisconnect) as exc_info, client.websocket_connect(path) as ws:
        ws.receive_json()
    assert exc_info.value.code == 4001


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/ws/system",
        "/api/v1/ws/agents",
        "/api/v1/ws/chat",
        "/api/v1/ws/models",
        "/api/v1/ws/notifications",
        "/ws/demo",
    ],
)
def test_ws_rejects_bad_token(client, path: str):
    """Every WS endpoint must reject connections with invalid token."""
    with pytest.raises(WebSocketDisconnect) as exc_info, client.websocket_connect(path, headers={"sec-websocket-protocol": "garbage-token"}) as ws:
        ws.receive_json()
    assert exc_info.value.code == 4001


def test_ws_demo_echo(client):
    """Demo echo action responds with the same text."""
    token = _make_token()
    with client.websocket_connect("/ws/demo", headers={"sec-websocket-protocol": token}) as ws:
        ws.send_json({"action": "echo", "text": "hello world"})
        resp = ws.receive_json()
        assert resp == {"action": "echo", "data": "hello world"}


def test_ws_demo_stream(client):
    """Demo stream action emits chunks ending with done=True."""
    token = _make_token()
    with client.websocket_connect("/ws/demo", headers={"sec-websocket-protocol": token}) as ws:
        ws.send_json({"action": "stream", "text": "a b c"})
        chunks = []
        while True:
            msg = ws.receive_json()
            chunks.append(msg)
            if msg.get("done"):
                break
        assert len(chunks) >= 3
        assert chunks[-1]["done"] is True
        assert chunks[-1]["chunk"] == ""


def test_ws_demo_unknown_action(client):
    """Demo responds with error for unknown actions."""
    token = _make_token()
    with client.websocket_connect("/ws/demo", headers={"sec-websocket-protocol": token}) as ws:
        ws.send_json({"action": "nonexistent"})
        resp = ws.receive_json()
        assert resp["action"] == "error"
        assert "Unknown action" in resp["message"]
