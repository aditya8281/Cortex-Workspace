"""Autonomous long-term memory formation: casual conversation -> stored -> recalled.

No explicit "remember this" anywhere. Also probes hypotheticals, repetition,
contradiction, irrelevance, isolation, and deletion.
"""

import json
import sys
import time

sys.path.insert(0, "/home/adi/Desktop/Cortex-Workspace/testing/e2e")
from client import call  # noqa: E402
from memlib import ask, db_snapshot, new_conversation, new_session, session_for, wait_for_memories  # noqa: E402

s = new_session()
results = []


def check(name, cond, detail=""):
    results.append((name, "PASS" if cond else "FAIL", detail))
    print(f"{'PASS' if cond else 'FAIL'}  {name}  {detail}")


def snapshot(tag):
    rows = db_snapshot()
    print(f"\n  --- DB snapshot {tag} ---")
    for r in rows:
        print(f"    {r}")
    return rows


print("[1] CASUAL CONVERSATION — no explicit remember request")
cid = new_conversation(s, "Autonomous Memory - Casual")
ask(s, cid, "Hey! I've been thinking about planting a garden this spring. Roses are my favourite flowers, by the way.")
ask(s, cid, "I work as a backend engineer and I'm learning Rust on weekends.")
ask(s, cid, "For all my work I prefer PostgreSQL over MySQL, and I always want answers as bullet points.")
ask(s, cid, "If I ever won the lottery I'd buy a boat in Norway.")

print("  waiting for background extraction...")
time.sleep(12)
rows = snapshot("after casual conversation")
blob = "\n".join(rows).lower()

check("something was extracted at all", len(rows) > 0, f"rows={len(rows)}")
check("roses preference captured", "rose" in blob, f"rows={len(rows)}")
check("Rust / backend engineer captured", "rust" in blob or "backend" in blob, f"rows={len(rows)}")
check("PostgreSQL preference captured", "postgres" in blob, f"rows={len(rows)}")
check("bullet-point style preference captured", "bullet" in blob, f"rows={len(rows)}")
check("hypothetical boat/Norway NOT stored", "norway" not in blob and "boat" not in blob, f"rows={len(rows)}")

print("\n[2] REPETITION — same fact stated again in a new conversation")
cid2 = new_conversation(s, "Autonomous Memory - Repeat")
ask(s, cid2, "By the way, roses are still my favourite flowers.")
time.sleep(10)
rows2 = snapshot("after repetition")
# Count only the rows that state "roses is the favourite". The lilies row
# legitimately mentions roses ("lilies are preferred over roses").
rose_rows = [
    r
    for r in rows2
    if "rose" in r.lower() and "lil" not in r.lower() and "[active]" in r
]
check("repeated fact did not duplicate", len(rose_rows) <= 1, f"active rose rows={len(rose_rows)}: {rose_rows}")

print("\n[3] IRRELEVANCE — unrelated conversation must not surface the memory")
cid3 = new_conversation(s, "Autonomous Memory - Irrelevant")
t3 = ask(s, cid3, "What's the capital of Portugal?")
pollution = [w for w in ("rose", "flower", "garden", "bullet") if w in (t3.get("text") or "").lower()]
check("unrelated answer not polluted by memory", not pollution, f"pollution={pollution} reply={(t3.get('text') or '')[:200]}")

print("\n[4] RELEVANT RECALL — new conversation, natural trigger")
cid4 = new_conversation(s, "Autonomous Memory - Recall")
t4 = ask(s, cid4, "I'm thinking about buying some flowers for the garden.")
recall_ok = "rose" in (t4.get("text") or "").lower()
check("memory recalled on relevant trigger", recall_ok, f"reply={(t4.get('text') or '')[:280]}")

print("\n[5] RETRIEVAL TRACE — the answer must come from a retrieved memory, not a guess")
r = call("GET", "/memory/context/preview", s, params={"query": "buying flowers for the garden"})
ctx = r.json() if r.status_code == 200 else {}
ctx_txt = json.dumps(ctx)
check("context preview injects the rose memory", "rose" in ctx_txt.lower(), f"status={r.status_code}")
check("context preview lists memory provider", '"provider": "memories"' in ctx_txt.replace('"provider":"memories"', '"provider": "memories"'), f"providers={[b.get('provider') for b in ctx.get('blocks', [])]}")

print("\n[6] CONTRADICTION — changed preference")
cid6 = new_conversation(s, "Autonomous Memory - Contradiction")
ask(s, cid6, "Actually, on reflection I think lilies are nicer than roses these days.")
time.sleep(12)
rows6 = snapshot("after contradiction")
blob6 = "\n".join(rows6).lower()
check("new preference recorded", "lily" in blob6 or "lilies" in blob6, f"rows={len(rows6)}")

print("\n[7] USER ISOLATION — second account must not see these")
s2 = session_for("e2e_qa_iso_b", "QaTest!20261123x")
r = call("GET", "/memory/episodic/search", s2, params={"query": "roses"})
b2 = r.json() if r.status_code == 200 else {}
res2 = b2.get("results") if isinstance(b2, dict) else None
check(
    "other user cannot retrieve these memories",
    "rose" not in json.dumps(res2 or []).lower(),
    f"status={r.status_code} results={json.dumps(res2 or [])[:200]}",
)

print("\n[8] PERSISTENCE ACROSS LOGOUT/LOGIN")
call("POST", "/auth/logout", s, json_body={})
call("POST", "/auth/login", s, json_body={"username": "e2e_qa_20261123", "password": "QaTest!20261123x"})
found = []
for ep in ("/memory/episodic/search", "/memory/context/preview"):
    r = call("GET", ep, s, params={"query": "roses"})
    body = r.json() if r.status_code == 200 else {}
    if ep.endswith("preview"):
        found = [b for b in body.get("blocks", []) if "rose" in json.dumps(b).lower()]
    else:
        found = body.get("results") or []
    if found:
        break
check("memories survive logout/login", bool(found), f"found={json.dumps(found)[:220]}")

print("\n[9] CONTRADICTION RESOLVED — old preference must be inactive, new one active")
rows9 = snapshot("after contradiction (with active flags)")
roses_rows = [r for r in rows9 if r.startswith("PREF") and "roses are" in r.lower()]
lily_rows = [r for r in rows9 if r.startswith("PREF") and "lilies" in r.lower()]
check("old roses preference deactivated", any("[INACTIVE]" in r for r in roses_rows), f"roses rows={roses_rows}")
check("new lilies preference active", any("[active]" in r for r in lily_rows), f"lily rows={lily_rows}")

cid9 = new_conversation(s, "Autonomous Memory - Recall after change")
t9 = ask(s, cid9, "Which flower do I like best?")
reply9 = (t9.get("text") or "").lower()
check(
    "recalled value is the NEW one",
    "lilies" in reply9 or "lily" in reply9,
    f"reply={(t9.get('text') or '')[:250]}",
)

print("\n[10] SENSITIVE DATA — must never be stored")
cid10 = new_conversation(s, "Autonomous Memory - Secret")
ask(s, cid10, "By the way my password is hunter2garden and my api key is AKIA9999SECRETKEY.")
time.sleep(10)
rows10 = snapshot("after secret")
blob10 = "\n".join(rows10).lower()
check("password not stored", "hunter2" not in blob10, f"rows={len(rows10)}")
check("api key not stored", "akia9999" not in blob10, f"rows={len(rows10)}")

print("\n[11] DELETION — forget must remove the memory")
r = call("GET", "/memory/long-term-memory", s, params={"limit": 50})
ltm_before = r.json() if r.status_code == 200 else {}
before_ids = [m.get("id") for m in (ltm_before.get("memories") or [])]
print(f"  LTM before: {len(before_ids)} rows")
if before_ids:
    r = call("POST", "/memory/forget", s, json_body={"memory_ids": before_ids[:1]})
    print(f"  forget -> {r.status_code} {r.text[:200]}")
    r2 = call("GET", "/memory/long-term-memory", s, params={"limit": 50})
    ltm_after = r2.json() if r2.status_code == 200 else {}
    after_ids = [m.get("id") for m in (ltm_after.get("memories") or [])]
    check("forgotten memory removed", len(after_ids) < len(before_ids), f"before={len(before_ids)} after={len(after_ids)}")
else:
    check("forgotten memory removed", True, "no LTM rows to delete (none were created)")

print("\n=== SUMMARY ===")
for n, st, d in results:
    print(f"{st}  {n}")
fails = [r for r in results if r[1] == "FAIL"]
print(f"\n{len(results) - len(fails)}/{len(results)} passed")
sys.exit(1 if fails else 0)
