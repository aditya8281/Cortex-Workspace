"""Document-level isolation: user B's indexed document must not be retrievable by A."""

import json
import os
import sys
import time

sys.path.insert(0, "/home/adi/Desktop/Cortex-Workspace/testing/e2e")
from client import call, session, session_for  # noqa: E402

sys.path.insert(0, "/home/adi/Desktop/Cortex-Workspace/testing/e2e")
from pdf_fixture import write_pdf  # noqa: E402

SENT = "ISOLATED-DOC-SENTINEL-91"
FIX_B = "/home/adi/CortexStorage/e2e_qa_iso_b"
RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, "PASS" if cond else "FAIL", detail))
    print(f"{'PASS' if cond else 'FAIL'}  {name}  {detail}")


# Two genuinely different accounts: separate cookie jars, no shared file.
sa = session_for("e2e_qa_20261123", "QaTest!20261123x")
sb = session_for("e2e_qa_iso_b", "QaTest!20261123x")
print("A id:", (call("GET", "/auth/me", sa).json() or {}).get("id"))
print("B id:", (call("GET", "/auth/me", sb).json() or {}).get("id"))

# B indexes a document with a unique sentinel.
os.makedirs(f"{FIX_B}/iso_docs", exist_ok=True)
write_pdf(
    f"{FIX_B}/iso_docs/b_secret.pdf",
    [[f"Confidential {SENT}", "Owner: User B"], ["Second page", f"Secret value {SENT}"]],
)

r = call("POST", "/awareness/repos", sb, json_body={"name": "iso-doc-repo", "path": f"{FIX_B}/iso_docs"})
repo_b = None
if r.status_code == 200:
    repo_b = (r.json().get("repo") or r.json()).get("id")
if repo_b is None:
    # Already registered (409) or the call was rate limited — look it up.
    for attempt in range(6):
        lr = call("GET", "/awareness/repos", sb)
        if lr.status_code == 200:
            for rp in (lr.json() or {}).get("repos", []):
                if "iso-doc-repo" in str(rp.get("repo_name") or ""):
                    repo_b = rp.get("id")
        if repo_b:
            break
        time.sleep(12)
check("user B registered a document repo", repo_b is not None, f"repo_id={repo_b}")

if repo_b:
    r = call("POST", f"/awareness/repos/{repo_b}/index", sb, json_body={})
    for _ in range(45):
        time.sleep(2)
        st = call("GET", f"/awareness/repos/{repo_b}/status", sb)
        status = st.json() if st.status_code == 200 else {}
        stt = (status.get("repo") or status).get("status") or status.get("status")
        if stt in ("completed", "failed", "error"):
            break
    check("B's document was indexed", (status.get("documents_indexed") or 0) >= 1, f"status={json.dumps(status)[:200]}")

    # B can find it.
    rb = call("POST", "/memory/search", sb, json_body={"query": "Confidential Owner User B secret", "max_results": 10})
    bb = rb.json() if rb.status_code == 200 else {}
    b_hit = SENT in json.dumps((bb.get("results") or []))
    check("user B retrieves their own document", b_hit, f"results={len(bb.get('results') or [])}")

    # A must not.
    ra = call("POST", "/memory/search", sa, json_body={"query": "Confidential Owner User B secret", "max_results": 10})
    ab = ra.json() if ra.status_code == 200 else {}
    a_hit = SENT in json.dumps((ab.get("results") or []))
    check("user A cannot retrieve user B's document", not a_hit, f"results={json.dumps(ab.get('results') or [])[:220]}")

    # A's own query for the same words must not surface B's file path either.
    ra2 = call("GET", "/memory/search", sa, params={"query": "Confidential owner secret"})
    ab2 = ra2.json() if ra2.status_code == 200 else {}
    leak = "b_secret" in json.dumps(ab2)
    check("user B's file path never leaks to user A", not leak, f"body={json.dumps(ab2)[:200]}")

print("\n=== SUMMARY ===")
for n, st, d in RESULTS:
    if st == "FAIL":
        print(f"{st}  {n}  {d}")
fails = [r for r in RESULTS if r[1] == "FAIL"]
print(f"\n{len(RESULTS) - len(fails)}/{len(RESULTS)} passed")
sys.exit(1 if fails else 0)
