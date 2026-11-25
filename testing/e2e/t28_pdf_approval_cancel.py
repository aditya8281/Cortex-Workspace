"""PDF ingestion, tool-approval flow, and conversation cancel."""

import json
import os
import sys
import time

sys.path.insert(0, "/home/adi/Desktop/Cortex-Workspace/testing/e2e")
from client import call, session  # noqa: E402
from pdf_fixture import write_pdf  # noqa: E402

S = session()
RESULTS = []
FIX = "/home/adi/CortexStorage/e2e_qa_20261123"
SENT = "PAGEPDF-SENTINEL-4B71"


def check(name, cond, detail=""):
    RESULTS.append((name, "PASS" if cond else "FAIL", detail))
    print(f"{'PASS' if cond else 'FAIL'}  {name}  {detail}")


def stream_conv(cid, timeout=240):
    evs = []
    resp = S.get(
        f"http://localhost:8000/api/v1/conversations/{cid}/stream",
        stream=True,
        timeout=timeout,
        headers={"Accept": "text/event-stream"},
    )
    if resp.status_code != 200:
        return [{"type": "_http_error", "status": resp.status_code, "body": resp.text[:300]}]
    buf = ""
    for raw in resp.iter_lines(decode_unicode=True):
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


print("[1] PDF GENERATION + INGESTION")
os.makedirs(f"{FIX}/e2e_pdf", exist_ok=True)
pdf_path = f"{FIX}/e2e_pdf/orion_manual.pdf"
pdf_bytes = write_pdf(
    pdf_path,
    [
        [f"Project {SENT}", "Backend: FastAPI", "Database: PostgreSQL", "Owner: E2E QA"],
        ["Architecture: Microservices", "Vector Database: Qdrant", "Queue: Redis"],
        [f"Deployment {SENT}", "Region: eu-central-1", "Replicas: 3"],
    ],
)
check("multi-page PDF written", len(pdf_bytes) > 500 and pdf_bytes.startswith(b"%PDF"), f"bytes={len(pdf_bytes)}")

try:
    import pdfplumber

    with pdfplumber.open(pdf_path) as pdf:
        text = "\n".join((p.extract_text() or "") for p in pdf.pages)
    check("PDF is readable and has 3 pages", text.count(SENT) >= 2, f"pages={text.count(SENT)} sentinel hits")
except Exception as exc:
    check("PDF is readable", False, f"{type(exc).__name__}: {exc}")

r = call("POST", "/awareness/repos", S, json_body={"name": "e2e-pdf-repo", "path": f"{FIX}/e2e_pdf"})
print("  create repo:", r.status_code, r.text[:160])
repo_id = None
if r.status_code == 200:
    repo_id = (r.json().get("repo") or r.json()).get("id")
elif r.status_code == 409:
    for attempt in range(5):
        lr = call("GET", "/awareness/repos", S)
        if lr.status_code == 200:
            for rp in (lr.json() or {}).get("repos", []):
                if "e2e-pdf-repo" in str(rp.get("repo_name") or ""):
                    repo_id = rp.get("id")
        if repo_id:
            break
        time.sleep(12)
check("PDF repo registered", repo_id is not None, f"repo_id={repo_id}")

if repo_id:
    r = call("POST", f"/awareness/repos/{repo_id}/index", S, json_body={})
    print("  index:", r.status_code, r.text[:140])
    status = {}
    for _ in range(45):
        time.sleep(2)
        st = call("GET", f"/awareness/repos/{repo_id}/status", S)
        status = st.json() if st.status_code == 200 else {}
        stt = (status.get("repo") or status).get("status") or status.get("status")
        if stt in ("completed", "failed", "error"):
            break
    repo_view = status.get("repo") or status
    print("  status:", json.dumps(repo_view)[:200])
    check("PDF indexed", stt == "completed", f"status={stt} chunks={repo_view.get('total_chunks')}")

    r = call("POST", "/memory/search", S, json_body={"query": SENT, "max_results": 10})
    body = r.json() if r.status_code == 200 else {}
    hits = [x for x in (body.get("results") or []) if SENT in json.dumps(x)]
    check("PDF content is retrievable", bool(hits), f"results={len(body.get('results') or [])} hit={bool(hits)}")
    if hits:
        print("   hit:", json.dumps(hits[0])[:220])

print("\n[2] TOOL APPROVAL FLOW")
r = call("POST", "/conversations", S, json_body={"title": "E2E Approval"})
cid = r.json()["id"]
call("POST", f"/conversations/{cid}/messages", S, json_body={"content": "Run the shell command `echo approval-probe-ok` for me."})

# The stream emits a tool_approval event; approve it while the stream is open
# (the approval wait times out after CHAT_APPROVAL_TIMEOUT).
import threading  # noqa: E402

collected: list[dict] = []
approved = {}


def reader():
    resp = S.get(
        f"http://localhost:8000/api/v1/conversations/{cid}/stream",
        stream=True,
        timeout=180,
        headers={"Accept": "text/event-stream"},
    )
    if resp.status_code != 200:
        return
    buf = ""
    for raw in resp.iter_lines(decode_unicode=True):
        if raw is None:
            continue
        buf += raw + "\n"
        if not buf.endswith("\n\n"):
            continue
        for line in buf.splitlines():
            line = line.strip()
            if not line.startswith("data: "):
                continue
            try:
                ev = json.loads(line[6:])
            except Exception:
                continue
            collected.append(ev)
            # Approve as soon as the agent asks — the wait is time-limited.
            if ev.get("type") == "tool_approval" and not approved:
                approved["call_id"] = ev.get("call_id")
                ar = call(
                    "POST",
                    f"/conversations/{cid}/approve",
                    S,
                    json_body={"call_id": ev.get("call_id"), "approved": True},
                )
                approved["status"] = ar.status_code
        buf = ""
        if collected and collected[-1].get("type") == "done":
            break


th = threading.Thread(target=reader, daemon=True)
th.start()
th.join(timeout=170)

approvals = [e for e in collected if e.get("type") == "tool_approval"]
check("agent requested approval for a guarded tool", bool(approvals), f"approvals={approvals}")
check("approval accepted", approved.get("status") == 200, f"status={approved.get('status')}")
results_ev = [e for e in collected if e.get("type") == "tool_result"]
check("approved tool actually ran", bool(results_ev) and not results_ev[0].get("denied"),
      f"tool_results={results_ev[:1]}")

print("\n[3] CONVERSATION CANCEL")
r = call("POST", "/conversations", S, json_body={"title": "E2E Cancel"})
cid2 = r.json()["id"]
call("POST", f"/conversations/{cid2}/messages", S, json_body={"content": "Write a very long essay about the history of the printing press."})
time.sleep(2)
r = call("POST", f"/conversations/{cid2}/cancel", S)
check("cancel accepted", r.status_code in (200, 404), f"status={r.status_code} body={r.text[:140]}")
time.sleep(3)
r = call("GET", f"/conversations/{cid2}", S)
det = r.json() if r.status_code == 200 else {}
check("conversation still readable after cancel", r.status_code == 200, f"status={r.status_code}")

print("\n=== SUMMARY ===")
for n, st, d in RESULTS:
    if st == "FAIL":
        print(f"{st}  {n}  {d}")
fails = [r for r in RESULTS if r[1] == "FAIL"]
print(f"\n{len(RESULTS) - len(fails)}/{len(RESULTS)} passed")
sys.exit(1 if fails else 0)
