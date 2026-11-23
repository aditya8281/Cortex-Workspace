"""Shared helpers for conversation-driven memory tests."""

import json
import sys
import time

sys.path.insert(0, "/home/adi/Desktop/Cortex-Workspace/testing/e2e")
from client import call, login as api_login, session  # noqa: E402

BASE = "http://localhost:8000"


def new_session():
    s = session()
    call("GET", "/auth/me", s)
    return s


def session_for(username, password):
    """A fresh session for a DIFFERENT account (does not share the cookie file)."""
    import requests

    s = requests.Session()
    r = api_login(username, password, s)
    if r.status_code != 200:
        raise SystemExit(f"login failed for {username}: {r.status_code} {r.text[:200]}")
    call("GET", "/auth/me", s)
    return s


def stream_conv(s, cid, timeout=300):
    evs = []
    r = s.get(
        f"{BASE}/api/v1/conversations/{cid}/stream",
        stream=True,
        timeout=timeout,
        headers={"Accept": "text/event-stream"},
    )
    if r.status_code != 200:
        return [{"type": "_http_error", "status": r.status_code, "body": r.text[:300]}]
    buf = ""
    for raw in r.iter_lines(decode_unicode=True):
        if raw is None:
            continue
        buf += raw + "\n"
        if not buf.endswith("\n\n"):
            continue
        for line in buf.splitlines():
            line = line.strip()
            if line.startswith("data: "):
                try:
                    evs.append(json.loads(line[6:]))
                except Exception:
                    pass
        buf = ""
        if evs and evs[-1].get("type") == "done":
            break
    return evs


def new_conversation(s, title):
    r = call("POST", "/conversations", s, json_body={"title": title})
    return r.json()["id"]


def ask(s, cid, text, wait=300):
    t0 = time.time()
    r = call("POST", f"/conversations/{cid}/messages", s, json_body={"content": text})
    if r.status_code not in (200, 202):
        return {"error": f"POST {r.status_code} {r.text[:200]}", "events": [], "text": ""}
    evs = stream_conv(s, cid, wait)
    types = [e.get("type") for e in evs]
    text_out = "".join(e.get("content", "") for e in evs if e.get("type") == "chunk")
    tools = [e for e in evs if e.get("type") in ("tool_call", "tool_result")]
    print(f"  [{text[:60]}] types={types[:5]} tools={len(tools)} {time.time() - t0:.1f}s")
    if text_out:
        print(f"    reply: {text_out[:260]}")
    return {"events": evs, "types": types, "text": text_out, "tools": tools}


def wait_for_memories(s, needle, timeout=90, endpoints=None):
    """Poll memory endpoints until `needle` shows up (case-insensitive)."""
    endpoints = endpoints or ["/memory/episodic/search", "/memory/long-term-memory"]
    deadline = time.time() + timeout
    seen = {}
    while time.time() < deadline:
        for ep in endpoints:
            params = {"query": needle} if "search" in ep or "preview" in ep else {"limit": 50}
            r = call("GET", ep, s, params=params)
            body = r.json() if r.status_code == 200 else {}
            seen[ep] = body
            if needle.lower() in json.dumps(body).lower():
                return True, seen
        time.sleep(2)
    return False, seen


def current_user_id() -> int:
    """The id of the logged-in test user (databases get reset, ids do not)."""
    r = call("GET", "/auth/me", session())
    return int((r.json() or {}).get("id") or 0)


def db_snapshot(user_id=None):
    """Read the memory tables for a user directly from Postgres."""
    import subprocess

    if user_id is None:
        user_id = current_user_id()

    sql = (
        "select 'LTM ' || coalesce(category,'?') || ' | ' || coalesce(title,'?') || ' | ' || coalesce(content,'?') "
        "|| CASE WHEN is_active THEN ' [active]' ELSE ' [INACTIVE]' END "
        "from long_term_memories where user_id={u} "
        "union all select 'PREF ' || coalesce(kind,'?') || ' | ' || coalesce(key,'?') || ' | ' || coalesce(value,'?') "
        "|| CASE WHEN is_active THEN ' [active]' ELSE ' [INACTIVE]' END "
        "from user_preferences where user_id={u} "
        "union all select 'EPIS ' || coalesce(emotion,'-') || ' | ' || coalesce(context->>'title','?') || ' | ' || coalesce(content,'?') "
        "from episodic_memories where user_id={u} "
        "union all select 'SEM ' || coalesce(category,'?') || ' | ' || coalesce(content,'?') "
        "from semantic_memories where user_id={u} "
        "order by 1"
    ).format(u=user_id)
    out = subprocess.run(
        ["psql", "postgresql://cortex:cortex@127.0.0.1:5435/cortex", "-tAc", sql],
        capture_output=True,
        text=True,
    )
    return [line for line in out.stdout.splitlines() if line.strip()]
