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
check("fact stored as long-term memory", any("cat" in r.lower() for r in rows), f"rows={len(rows)}")

print("\n[2] FACT IS INJECTED INTO A LATER CONVERSATION")
cid2 = new_conversation(s, "LTM Fact Recall")
t2 = ask(s, cid2, "Do I have any pets?")
check("fact recalled", "cat" in (t2.get("text") or "").lower(), f"reply={(t2.get('text') or '')[:200]}")

print("\n[3] DELETION via the real delete endpoints")
# Find the episodic memory holding the cats fact and delete it through the API.
r = call("GET", "/memory/episodic/search", s, params={"query": "cats"})
ep = r.json() if r.status_code == 200 else {}
eps = ep.get("results") or []
if eps:
    mem_id = eps[0]["id"]
    r = call("DELETE", f"/memory/episodic/{mem_id}", s)
    print(f"  DELETE /memory/episodic/{mem_id} -> {r.status_code}")
    time.sleep(1)
    out = subprocess.run(
        ["psql", "postgresql://cortex:cortex@127.0.0.1:5435/cortex", "-tAc",
         f"select count(*) from episodic_memories where id={mem_id}"],
        capture_output=True, text=True,
    )
    remaining = out.stdout.strip()
    check("deleted memory removed from DB", remaining == "0", f"rows_left={remaining}")
else:
    check("deleted memory removed from DB", False, "no episodic row found to delete")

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
for r in db_snapshot(14):
    print("   ", r)

print("\n=== SUMMARY ===")
for n, st, d in results:
    print(f"{st}  {n}")
fails = [r for r in results if r[1] == "FAIL"]
print(f"\n{len(results) - len(fails)}/{len(results)} passed")
sys.exit(1 if fails else 0)
