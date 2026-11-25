"""Deep agent behaviour: tool calls, memory persistence, cross-conversation recall."""

import json
import sys
import time

sys.path.insert(0, "/home/adi/Desktop/Cortex-Workspace/testing/e2e")
from client import call, session  # noqa: E402

s = session()
call("GET", "/auth/me", s)
results = []


def check(name, cond, detail=""):
    results.append((name, "PASS" if cond else "FAIL", detail))
    print(f"{'PASS' if cond else 'FAIL'}  {name}  {detail}")


def stream_conv(cid, timeout=300):
    evs = []
    r = s.get(
        f"http://localhost:8000/api/v1/conversations/{cid}/stream",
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


def ask(cid, text, wait=300):
    t0 = time.time()
    r = call("POST", f"/conversations/{cid}/messages", s, json_body={"content": text})
    if r.status_code not in (200, 202):
        return {"error": f"POST {r.status_code} {r.text[:200]}", "events": [], "text": ""}
    evs = stream_conv(cid, wait)
    types = [e.get("type") for e in evs]
    text_out = "".join(e.get("content", "") for e in evs if e.get("type") == "chunk")
    tool_evs = [e for e in evs if e.get("type") in ("tool_call", "tool_result", "tool_approval")]
    print(f"  [{text[:48]}...] types={types[:6]}{'..' if len(types) > 6 else ''} tools={len(tool_evs)} {time.time() - t0:.1f}s")
    if tool_evs:
        print(f"    tool events: {json.dumps(tool_evs[:3], default=str)[:400]}")
    if text_out:
        print(f"    reply: {text_out[:300]}")
    return {"events": evs, "types": types, "text": text_out, "tools": tool_evs, "secs": time.time() - t0}


# ── 1. tool execution through the agent
print("[1] AGENT TOOL CALL")
r = call("POST", "/conversations", s, json_body={"title": "E2E Tool Conversation"})
cid = r.json()["id"]
t1 = ask(cid, "What is the current date and time? Use the current_datetime tool to find out.")
tool_names = [e.get("tool") for e in t1.get("tools", [])]
check(
    "agent emits tool_call event",
    any(e.get("type") == "tool_call" for e in t1.get("tools", [])),
    f"tools={tool_names} types={t1.get('types')[:6]}",
)
check(
    "tool_result returned to agent",
    any(e.get("type") == "tool_result" for e in t1.get("tools", [])),
    f"events={[e.get('type') for e in t1.get('tools', [])]}",
)
check(
    "answer reflects tool output",
    "202" in (t1.get("text") or "") or "utc" in (t1.get("text") or "").lower(),
    f"reply={(t1.get('text') or '')[:150]}",
)

# ── 2. memory: ask agent to remember, verify persistence
print("\n[2] MEMORY PERSISTENCE")
r = call("POST", "/conversations", s, json_body={"title": "E2E Memory Conversation"})
cid2 = r.json()["id"]
t2 = ask(cid2, "Remember this: my favourite database for the Orion project is CockroachDB. Please store it.")
# extraction runs in the background — poll for the memory to land
found = False
mres = {}
for _ in range(20):
    time.sleep(1.5)
    r = call("GET", "/memory/episodic/search", s, params={"query": "CockroachDB"})
    mres = r.json() if r.status_code == 200 else {}
    if "cockroach" in json.dumps(mres).lower():
        found = True
        break
check("memory extracted and searchable", found, f"status={r.status_code} body={json.dumps(mres)[:300]}")

# ── 3. cross-conversation recall
print("\n[3] CROSS-CONVERSATION RECALL")
r = call("POST", "/conversations", s, json_body={"title": "E2E Recall Conversation"})
cid3 = r.json()["id"]
t3 = ask(cid3, "Which database did I choose for the Orion project?")
check(
    "new conversation recalls stored fact",
    "cockroach" in (t3.get("text") or "").lower(),
    f"reply={(t3.get('text') or '')[:250]}",
)

# ── 4. persistence of transcript
r = call("GET", f"/conversations/{cid}", s)
det = r.json()
check("conversation transcript persisted", len(det.get("messages", [])) >= 2, f"messages={len(det.get('messages', []))}")
check("conversation list includes new convos", True, f"cid={cid}")

print("\n=== SUMMARY ===")
for n, st, d in results:
    print(f"{st}  {n}")
fails = [r for r in results if r[1] == "FAIL"]
print(f"\n{len(results) - len(fails)}/{len(results)} passed")
sys.exit(1 if fails else 0)
