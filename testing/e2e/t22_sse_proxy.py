"""Compare backend SSE vs the Next.js SSE proxy the browser actually uses."""

import sys
import time

sys.path.insert(0, "/home/adi/Desktop/Cortex-Workspace/testing/e2e")
from client import call, session  # noqa: E402

s = session()
call("GET", "/auth/me", s)

r = call("POST", "/conversations", s, json_body={"title": "SSE Proxy Check"})
cid = r.json()["id"]
print("conversation:", cid)

r = call("POST", f"/conversations/{cid}/messages", s, json_body={"content": "Say hello in one short sentence."})
print("post message:", r.status_code, r.text[:120])

# 1) backend stream directly
print("\n--- backend stream (direct) ---")
with s.get(
    f"http://localhost:8000/api/v1/conversations/{cid}/stream",
    stream=True,
    timeout=120,
    headers={"Accept": "text/event-stream"},
) as resp:
    print("status:", resp.status_code, "headers:", dict(resp.headers).get("content-type"))
    n = 0
    for line in resp.iter_lines(decode_unicode=True):
        if line:
            print("  ", line[:160])
            n += 1
        if n > 8:
            break

# 2) through the Next.js proxy the browser uses
print("\n--- Next.js proxy stream (/sse/...) ---")
s2 = session()
r = s2.post(
    "http://localhost:3000/api/v1/auth/login",
    json={"username": "e2e_qa_20261123", "password": "QaTest!20261123x"},
    timeout=30,
)
print("proxy login:", r.status_code)
with s2.get(
    f"http://localhost:3000/sse/v1/conversations/{cid}/stream",
    stream=True,
    timeout=120,
    headers={"Accept": "text/event-stream"},
) as resp:
    print("status:", resp.status_code, "headers:", dict(resp.headers).get("content-type"))
    n = 0
    for line in resp.iter_lines(decode_unicode=True):
        if line:
            print("  ", line[:160])
            n += 1
        if n > 8:
            break
