"""Fact→LTM storage, deletion, consolidation, and restart persistence."""

import json
import subprocess
import sys
import time

sys.path.insert(0, "/home/adi/Desktop/Cortex-Workspace/testing/e2e")
from client import call  # noqa: E402
from memlib import ask, db_snapshot, new_conversation, new_session  # noqa: E402

s = new_session()
results = []


def check(name, cond, detail=""):
    results.append((name, "PASS" if cond else "FAIL", detail))
    print(f"{'PASS' if cond else 'FAIL'}  {name}  {detail}")


def ltm_rows():
    out = subprocess.run(
        ["psql", "postgresql://cortex:cortex@127.0.0.1:5435/cortex", "-tAc",
         "select id||' | '||category||' | '||title||' | '||content||' | active='||is_active "
         "from long_term_memories where user_id=14 order by id"],
        capture_output=True, text=True,
    )
    return [line for line in out.stdout.splitlines() if line.strip()]


print("[1] FACT → LONG-TERM MEMORY")
cid = new_conversation(s, "LTM Fact Storage")
ask(s, cid, "For the record, I have two cats and both of them are orange tabbies.")
time.sleep(14)
rows = ltm_rows()
print("  LTM rows:", rows)
# The extraction decides the category (fact / preference / episode). Accept it
# in any of the memory stores — what matters is that it was stored.
all_rows = db_snapshot()
check(
    "fact stored as a durable memory",
    any("cat" in r.lower() for r in all_rows),
    f"ltm={len(rows)} all={len(all_rows)}",
)

print("\n[2] FACT IS INJECTED INTO A LATER CONVERSATION")
# Wait for the async extraction to land before asking in a new conversation.
for _ in range(20):
    time.sleep(1.5)
    r = call("GET", "/memory/long-term-memory", s, params={"limit": 20})
    if "cat" in json.dumps(r.json()).lower():
        break
cid2 = new_conversation(s, "LTM Fact Recall")
t2 = ask(s, cid2, "Do I have any pets?")
reply = (t2.get("text") or "").lower()
# The answer must affirm possession — an echo of the word "cats" is not recall.
import re as _re
_flat = reply.replace("you've", "you have").replace("you'd", "you would").replace("you're", "you are")
affirmed = bool(_re.search(r"\b(you|your)\s+(have|got|own|keep|raised)\b[^.]{0,40}cats", _flat)) or \
            bool(_re.search(r"\byes\b", _flat[:40]))
check("fact recalled (affirmative, not an echo)", affirmed, f"reply={(t2.get('text') or '')[:220]}")

print("\n[3] DELETION via the real delete endpoints")
# The fact may live as a long-term memory or an episode — delete whichever exists.
ltm_ids = []
r = call("GET", "/memory/long-term-memory", s, params={"limit": 50})
for m in (r.json() or {}).get("grouped", {}).get("fact", []) or []:
    if "cat" in (m.get("content") or "").lower():
        ltm_ids.append(m["id"])
r = call("GET", "/memory/episodic/search", s, params={"query": "cats"})
eps = (r.json() or {}).get("results") or []
ep_ids = [m["id"] for m in eps if "cat" in (m.get("content") or "").lower()]

deleted = 0
for mid in ltm_ids:
    rr = call("DELETE", f"/memory/long-term-memory/{mid}", s)
    print(f"  DELETE /memory/long-term-memory/{mid} -> {rr.status_code}")
    if rr.status_code in (200, 204):
        deleted += 1
for mid in ep_ids:
    rr = call("DELETE", f"/memory/episodic/{mid}", s)
    print(f"  DELETE /memory/episodic/{mid} -> {rr.status_code}")
    if rr.status_code in (200, 204):
        deleted += 1
time.sleep(1)
out = subprocess.run(
    ["psql", "postgresql://cortex:cortex@127.0.0.1:5435/cortex", "-tAc",
     "select (select count(*) from long_term_memories where content ilike '%cat%' and user_id=14 and is_active)"
     " + (select count(*) from episodic_memories where content ilike '%cat%' and user_id=14)"],
    capture_output=True, text=True,
)
remaining = out.stdout.strip()
check("deleted memory removed from DB", deleted > 0 and remaining == "0", f"deleted={deleted} rows_left={remaining}")

print("\n[4] CONSOLIDATION actually runs")
out = subprocess.run(
    ["grep", "-c", "Consolidation for user", "logs/cortex.log"], capture_output=True, text=True, cwd="/home/adi/Desktop/Cortex-Workspace"
)
count = out.stdout.strip()
print(f"  consolidation log entries: {count}")
if count in ("0", ""):
    # Trigger it directly through the service and confirm it executes.
    r = subprocess.run(
        ["/home/adi/Desktop/Cortex-Workspace/.venv/bin/python", "-c",
         "import sys; sys.path.insert(0,'/home/adi/Desktop/Cortex-Workspace');"
         "import asyncio;"
         "from backend.app.services.memory.jobs import run_memory_consolidation;"
         "print(asyncio.run(run_memory_consolidation(user_id=14)))"],
        capture_output=True, text=True, cwd="/home/adi/Desktop/Cortex-Workspace",
    )
    print("  direct run:", (r.stdout or r.stderr)[-400:])
    check("consolidation executes", r.returncode == 0, f"rc={r.returncode}")
else:
    check("consolidation executes", True, f"{count} periodic runs logged")

print("\n[5] FULL SNAPSHOT")
for r in db_snapshot():
    print("   ", r)

print("\n=== SUMMARY ===")
for n, st, d in results:
    print(f"{st}  {n}")
fails = [r for r in results if r[1] == "FAIL"]
print(f"\n{len(results) - len(fails)}/{len(results)} passed")
sys.exit(1 if fails else 0)
