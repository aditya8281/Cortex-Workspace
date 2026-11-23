"""File lifecycle: upload → store on disk → index → retrieve → delete.

Exercises the vault file store and the awareness repo indexing path with real
files that contain unique sentinels.
"""

import json
import os
import subprocess
import sys
import time

sys.path.insert(0, "/home/adi/Desktop/Cortex-Workspace/testing/e2e")
from client import call, session  # noqa: E402

S = session()
RESULTS = []
FIX = "/home/adi/CortexStorage/e2e_qa_20261123"
SENT = "ORION-SENTINEL-9F3A"


def check(name, cond, detail=""):
    RESULTS.append((name, "PASS" if cond else "FAIL", detail))
    print(f"{'PASS' if cond else 'FAIL'}  {name}  {detail}")


def on_disk(path_frag):
    out = subprocess.run(["find", FIX, "-name", f"*{path_frag}*"], capture_output=True, text=True)
    return [p for p in out.stdout.splitlines() if p]


print("[1] CREATE FIXTURES")
os.makedirs(f"{FIX}/e2e_docs", exist_ok=True)
docs = {
    "orion_notes.txt": f"Project {SENT}\nBackend: FastAPI\nDatabase: PostgreSQL\nOwner: E2E QA\n",
    "orion_readme.md": f"# {SENT}\n\nArchitecture: Microservices\nQueue: Redis\n",
    "orion_data.csv": f"name,value\nproject,{SENT}\nlatency_ms,42\n",
    "orion_conf.json": json.dumps({"project": SENT, "vector_db": "Qdrant", "backend": "FastAPI"}),
    "orion_broken.exe": "\x00\x01\x02not a real binary\x00",
}
for name, body in docs.items():
    with open(f"{FIX}/e2e_docs/{name}", "w") as fh:
        fh.write(body)
print(f"  wrote {len(docs)} files to {FIX}/e2e_docs")
check("fixtures written", all(os.path.exists(f"{FIX}/e2e_docs/{n}") for n in docs))

print("\n[2] REPO INDEX — index the fixture directory")
r = call("POST", "/awareness/repos", S, json_body={"name": "e2e-orion", "path": f"{FIX}/e2e_docs"})
print("  create repo:", r.status_code, r.text[:200])
repo_id = None
if r.status_code == 200:
    repo_id = (r.json().get("repo") or r.json()).get("id")
elif r.status_code == 409:
    for attempt in range(5):
        lr = call("GET", "/awareness/repos", S)
        if lr.status_code == 200:
            for rp in (lr.json() or {}).get("repos", []):
                if "e2e-orion" in str(rp.get("repo_name") or ""):
                    repo_id = rp.get("id")
                    break
        if repo_id:
            break
        time.sleep(12)
check("repo registered", repo_id is not None, f"repo_id={repo_id}")

if repo_id:
    r = call("POST", f"/awareness/repos/{repo_id}/index", S, json_body={})
    print("  index:", r.status_code, r.text[:160])
    status = {}
    for _ in range(40):
        time.sleep(2)
        st = call("GET", f"/awareness/repos/{repo_id}/status", S)
        status = st.json() if st.status_code == 200 else {}
        stt = (status.get("repo") or status).get("status") or status.get("status")
        if stt in ("completed", "failed", "error"):
            break
    print("  status:", json.dumps(status)[:250])
    check("index job reaches a terminal state", (status.get("status") or (status.get("repo") or {}).get("status")) in ("completed", "failed", "error"),
          f"status={json.dumps(status)[:160]}")

print("\n[3] RETRIEVAL — the indexed content must be searchable")
r = call("POST", "/memory/search", S, json_body={"query": SENT, "max_results": 10})
body = r.json() if r.status_code == 200 else {}
results = body.get("results") or []
hit = any(SENT in json.dumps(x) for x in results)
check("indexed sentinel is retrievable", r.status_code == 200 and hit,
      f"status={r.status_code} results={len(results)} body={json.dumps(body)[:220]}")

r = call("GET", "/memory/search", S, params={"query": SENT, "max_results": 10})
body = r.json() if r.status_code == 200 else {}
results = body.get("results") or []
check("GET search finds it too", any(SENT in json.dumps(x) for x in results),
      f"results={len(results)} body={json.dumps(body)[:200]}")

print("\n[4] VAULT FILE STORE — upload / list / delete")
r = call("GET", "/privacy/vault/status", S)
print("  vault status:", r.status_code, r.text[:200])
r = call("POST", "/privacy/vault/unlock", S, json_body={"vault_password": "QaTest!20261123x"})
print("  unlock:", r.status_code, r.text[:200])
check("vault unlocks with the account vault password", r.status_code == 200, f"status={r.status_code} body={r.text[:180]}")

r = call("POST", "/privacy/vault/files/upload", S,
         files={"file": ("vault_upload.txt", open(f"{FIX}/e2e_docs/orion_notes.txt", "rb"))})
print("  upload:", r.status_code, r.text[:220])
upload_ok = r.status_code in (200, 201)
check("vault upload succeeds", upload_ok, f"status={r.status_code} body={r.text[:180]}")

if upload_ok:
    r = call("GET", "/privacy/vault/files", S)
    listed = r.text
    check("uploaded file appears in the vault listing", "vault_upload" in listed,
          f"status={r.status_code} contains={'vault_upload' in listed}")
    hits = on_disk("vault_upload")
    check("uploaded file exists on disk", bool(hits), f"paths={hits}")

    r = call("POST", "/privacy/vault/search", S, json_body={"query": "orion"})
    print("  vault search:", r.status_code, r.text[:200])

print("\n[5] DELETE — files must leave both the vault and the disk")
r = call("DELETE", "/privacy/vault/files/vault_upload.txt", S)
print("  delete:", r.status_code, r.text[:200])
time.sleep(1)
hits = on_disk("vault_upload")
check("deleted file removed from disk", not hits, f"remaining={hits}")

print("\n[6] MALFORMED FILE — must be a 4xx, not a 500")
r = call("POST", "/privacy/vault/files/upload", S,
         files={"file": ("broken.exe", open(f"{FIX}/e2e_docs/orion_broken.exe", "rb"))})
print("  upload broken:", r.status_code, r.text[:200])
check("malformed upload does not 500", r.status_code < 500, f"status={r.status_code}")

print("\n=== SUMMARY ===")
for n, st, d in RESULTS:
    print(f"{st}  {n}")
fails = [r for r in RESULTS if r[1] == "FAIL"]
print(f"\n{len(RESULTS) - len(fails)}/{len(RESULTS)} passed")
sys.exit(1 if fails else 0)
