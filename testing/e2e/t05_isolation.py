"""Cross-user isolation proof: user B indexes a repo, user A must not see it."""

import json
import os
import sys
import time

sys.path.insert(0, "/home/adi/Desktop/Cortex-Workspace/testing/e2e")
from client import CREDS, call, session  # noqa: E402

SENTINEL = "ZEBRAFISH-ISOLATION-7C2E"
FIXTURE_DIR = "/home/adi/CortexStorage/e2e_qa_iso_b/iso_repo"


def make_fixture():
    os.makedirs(FIXTURE_DIR, exist_ok=True)
    with open(os.path.join(FIXTURE_DIR, "secret_notes.py"), "w") as fh:
        fh.write(
            f'"""Fixture for isolation test."""\n\n'
            f'DEPLOY_KEY = "{SENTINEL}"\n\n'
            f'def describe():\n    return "The deployment key is {SENTINEL} and it is confidential."\n'
        )


def hits(body):
    """Count sentinel occurrences in RESULT CONTENT only (not the echoed query)."""
    results = body.get("results") if isinstance(body, dict) else None
    return SENTINEL in json.dumps(results or [])


def login(username, password):
    s = session()
    r = call("POST", "/auth/login", s, json_body={"username": username, "password": password})
    assert r.status_code == 200, f"login failed for {username}: {r.status_code} {r.text[:200]}"
    return s


results = []


def check(name, cond, detail=""):
    results.append((name, "PASS" if cond else "FAIL", detail))
    print(f"{'PASS' if cond else 'FAIL'}  {name}  {detail}")


make_fixture()

# ── user B: register + index a repo ────────────────────────────────
creds_b = dict(CREDS, username="e2e_qa_iso_b", full_name="Isolation User B", nickname="IsoB")
rb = call("POST", "/auth/register", session(), json_body=creds_b)
if rb.status_code != 200 and "already registered" not in rb.text:
    print("register B failed:", rb.status_code, rb.text[:200])
sb = login("e2e_qa_iso_b", CREDS["password"])
call("GET", "/auth/me", sb)

r = call("POST", "/awareness/repos", sb, json_body={"name": "iso-repo-b", "path": FIXTURE_DIR})
print("B create repo:", r.status_code, r.text[:200])
repo_b = None
if r.status_code in (200, 409):
    body = r.json() if r.status_code == 200 else {}
    repo_b = (body.get("repo") or body).get("id")
    if repo_b is None:
        lr = call("GET", "/awareness/repos", sb)
        repos = (lr.json() or {}).get("repos") or []
        for rp in repos:
            if "iso-repo-b" in str(rp.get("repo_name") or rp.get("name") or ""):
                repo_b = rp.get("id")
                break

if repo_b:
    r = call("POST", f"/awareness/repos/{repo_b}/index", sb, json_body={})
    print("B index repo:", r.status_code, r.text[:200])
    for _ in range(40):
        time.sleep(2)
        st = call("GET", f"/awareness/repos/{repo_b}/status", sb)
        d = st.json() if st.status_code == 200 else {}
        stt = (d.get("repo") or d).get("status") or d.get("status")
        chunks = (d.get("repo") or d).get("total_chunks")
        if stt in ("completed", "indexed", "ready", "failed", "error"):
            break
    print("B index status:", st.status_code, str(d)[:300])

# ── user A searches for B's content ────────────────────────────────
sa = login(CREDS["username"], CREDS["password"])
call("GET", "/auth/me", sa)

r = call("POST", "/memory/search", sa, json_body={"query": SENTINEL, "max_results": 10})
a_body = r.json() if r.status_code == 200 else {}
a_hits = hits(a_body)
print("A search status:", r.status_code, "hits:", a_hits, str(a_body)[:300])
check("user A cannot see user B's indexed content", not a_hits, f"status={r.status_code} body={str(a_body)[:200]}")

# B must see it (proves the content really was indexed)
if repo_b:
    r = call("POST", "/memory/search", sb, json_body={"query": SENTINEL, "max_results": 10})
    b_body = r.json() if r.status_code == 200 else {}
    b_hits = hits(b_body)
    print("B search status:", r.status_code, "hits:", b_hits, str(b_body)[:300])
    check("user B finds own indexed content", b_hits, f"status={r.status_code}")
else:
    check("user B finds own indexed content", False, "repo creation failed — content never indexed")

# GET variant too
r = call("GET", "/memory/search", sa, params={"query": SENTINEL})
g_body = r.json() if r.status_code == 200 else {}
check("GET /memory/search also isolated", not hits(g_body), f"status={r.status_code} body={str(g_body)[:200]}")

print("\n=== SUMMARY ===")
for n, st, d in results:
    print(f"{st}  {n}")
fails = [r for r in results if r[1] == "FAIL"]
print(f"\n{len(results) - len(fails)}/{len(results)} passed")
sys.exit(1 if fails else 0)
