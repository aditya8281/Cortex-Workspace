"""Real agent conversation: create -> send -> SSE -> verify persistence -> multi-turn."""

import json
import sys
import time

sys.path.insert(0, "/home/adi/Desktop/Cortex-Workspace/testing/e2e")
from client import call, session  # noqa: E402

s = session()
# ensure CSRF cookie exists (set on first GET)
call("GET", "/auth/me", s)

events = []


def stream_conv(cid, timeout=240):
    """Consume SSE from backend directly."""
    evs = []
    r = s.get(
        f"http://localhost:8000/api/v1/conversations/{cid}/stream",
        stream=True,
        timeout=timeout,
        headers={"Accept": "text/event-stream"},
    )
    if r.status_code != 200:
        return [{"type": "_http_error", "status": r.status_code, "body": r.text[:400]}]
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


def ask(cid, text, wait=240):
    t0 = time.time()
    r = call("POST", f"/conversations/{cid}/messages", s, json_body={"content": text})
    print(f"  POST message -> {r.status_code} {r.text[:200]}")
    if r.status_code not in (200, 202):
        return {"error": r.text[:400]}
    evs = stream_conv(cid, wait)
    types = [e.get("type") for e in evs]
    text_out = "".join(e.get("content", "") for e in evs if e.get("type") == "token")
    tools = [e for e in evs if e.get("type") in ("tool_call", "tool_result")]
    print(f"  SSE types: {types[:8]}{'...' if len(types) > 8 else ''} | tools={len(tools)} | {time.time() - t0:.1f}s")
    if tools:
        print(f"  TOOL EVENTS: {json.dumps(tools[:4], default=str)[:600]}")
    if text_out:
        print(f"  REPLY: {text_out[:400]}")
    return {"events": evs, "types": types, "text": text_out, "tools": tools, "secs": time.time() - t0}


# ── create conversation
r = call("POST", "/conversations", s, json_body={"title": "E2E QA Conversation"})
conv = r.json()
cid = conv["id"]
print(f"conversation id={cid} status={r.status_code}")

# ── turn 1: basic question
print("\n[TURN 1] basic question")
t1 = ask(cid, "What is the capital of France? Answer in one short sentence.")

# ── turn 2: follow-up requiring context
print("\n[TURN 2] follow-up requiring context")
t2 = ask(cid, "What did I just ask you about?")

# ── verify persistence
r = call("GET", f"/conversations/{cid}", s)
det = r.json()
msgs = det.get("messages", [])
print(f"\n[PERSIST] GET conversation -> {r.status_code} messages={len(msgs)}")
for m in msgs:
    print(f"  {m['role']}: {m['content'][:120]}")

ok = len(msgs) >= 4 and t1.get("text") and t2.get("text")
print(f"\nRESULT: {'PASS' if ok else 'FAIL'} — {len(msgs)} persisted messages, replies present")
sys.exit(0 if ok else 1)
