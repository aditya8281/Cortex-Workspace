"""Prove the backend stays responsive while a folder is indexing.

Indexing used to run synchronously inside the async task, which blocked the
event loop: the API answered nothing until the index finished, and the
browser saw socket hang ups. This indexes a folder and measures the latency
of ordinary API calls while the job runs.
"""

import sys
import time

sys.path.insert(0, "/home/adi/Desktop/Cortex-Workspace/testing/e2e")

from client import call, session_for  # noqa: E402

TARGET = "/home/adi/Desktop/Cortex-Workspace/docs"
USER = "e2e_qa_20261124"
PASS = "QaTest!20261124x"


def main():
    s = session_for(USER, PASS)
    call("GET", "/agents", s=s)  # CSRF warm-up

    repos = call("GET", "/awareness/repos", s=s).json().get("repos", [])
    repo_id = next((r["id"] for r in repos if r["repo_path"] == TARGET), None)
    if repo_id is None:
        created = call(
            "POST",
            "/awareness/repos",
            s=s,
            json_body={"name": "docs", "path": TARGET},
        )
        payload = created.json()
        if "repo" not in payload:
            print("create failed:", created.status_code, payload)
            return
        repo_id = payload["repo"]["id"]

    print("indexing repo", repo_id, TARGET)
    started = call(
        "POST",
        f"/awareness/repos/{repo_id}/index",
        s=s,
        json_body={"force": True},
    )
    print("index request:", started.status_code, started.text[:90])

    # Measure ordinary API latency while the index job runs.
    worst = 0.0
    samples = []
    for _ in range(12):
        t0 = time.time()
        call("GET", "/awareness/repos", s=s)
        dt = time.time() - t0
        samples.append(dt)
        worst = max(worst, dt)
        time.sleep(0.5)

    print("samples (ms):", [int(s * 1000) for s in samples])
    print(f"worst latency while indexing: {int(worst * 1000)} ms")

    # Wait for the job to finish.
    status = {}
    for _ in range(60):
        status = call("GET", f"/awareness/repos/{repo_id}/status", s=s).json()
        if status.get("status") in ("completed", "failed", "error"):
            break
        time.sleep(3)

    print(
        "index status:",
        status.get("status"),
        "| files:",
        status.get("total_files"),
        "| chunks:",
        status.get("total_chunks"),
    )
    ok = worst < 1.0 and status.get("total_files", 0) > 0
    print("RESULT:", "responsive during indexing ✓" if ok else "PROBLEM ✗")


if __name__ == "__main__":
    main()
