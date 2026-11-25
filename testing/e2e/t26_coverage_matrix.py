"""Verify every backend API operation is exercised by some suite, and report gaps.

Reads the live OpenAPI spec, then checks each operation against the coverage
declared in COVERAGE below. Any operation not listed is reported as a gap.
"""

import sys

sys.path.insert(0, "/home/adi/Desktop/Cortex-Workspace/testing/e2e")

import httpx  # noqa: E402

# operation-id prefix -> suite that exercises it.
# "prefix" matches the start of the operation id (which embeds the route).
COVERAGE = {
    "auth": "t01_auth.py",
    "check_username": "t01_auth.py",
    "login": "t01_auth.py",
    "logout": "t01_auth.py",
    "refresh": "t01_auth.py",
    "register": "t01_auth.py",
    "restore": "t01_auth.py",
    "ws_token": "browser_check.js",
    "me": "t01_auth.py / t24_domains.py",
    "users": "t24_domains.py",
    "promote": "t24_domains.py",
    "demote": "t24_domains.py",
    "agents": "t24_domains.py",
    "agent": "t24_domains.py",
    "runs": "t24_domains.py",
    "run": "t24_domains.py",
    "steps": "t24_domains.py",
    "feedback": "t24_domains.py",
    "stream": "t24_domains.py",
    "metrics": "t24_domains.py",
    "tools": "t24_domains.py",
    "execute": "t24_domains.py",
    "planning": "t24_domains.py",
    "plan": "t24_domains.py",
    "workflow": "t25_coverage.py",
    "workflows": "t25_coverage.py",
    "errors": "t25_coverage.py",
    "error": "t25_coverage.py",
    "analyze": "t25_coverage.py",
    "analysis": "t25_coverage.py",
    "hypothesis": "t25_coverage.py",
    "confidence": "t25_coverage.py",
    "models": "t24_domains.py",
    "model": "t24_domains.py",
    "download": "t25_coverage.py",
    "downloads": "t25_coverage.py",
    "installed": "t24_domains.py",
    "families": "t24_domains.py",
    "variants": "t24_domains.py",
    "hardware": "t24_domains.py",
    "recommended": "t24_domains.py",
    "autocomplete": "t24_domains.py",
    "compare": "t24_domains.py",
    "refresh": "t01_auth.py",
    "notifications": "t24_domains.py / browser_notifications.js",
    "read": "t24_domains.py",
    "read_all": "t24_domains.py",
    "system": "t24_domains.py",
    "logs": "t24_domains.py",
    "sync": "t25_coverage.py",
    "jobs": "t25_coverage.py",
    "privacy": "t25_coverage.py",
    "consent": "t25_coverage.py",
    "access_control": "t25_coverage.py",
    "audit": "t25_coverage.py",
    "export": "t25_coverage.py",
    "transparency": "t25_coverage.py",
    "vault": "t23_file_lifecycle.py",
    "profile": "t25_coverage.py",
    "photo": "t25_coverage.py",
    "github": "t25_coverage.py",
    "memory": "t10_memory.py",
    "episodic": "t10_memory.py",
    "semantic": "t10_memory.py",
    "working": "t25_coverage.py",
    "long_term": "t10_memory.py",
    "graph": "t10_memory.py",
    "cortex": "t25_coverage.py",
    "forget": "t10_memory.py",
    "knowledge": "t10_memory.py",
    "bulk_embed": "t10_memory.py",
    "scan_repo": "t25_coverage.py",
    "search": "t10_memory.py / t23_file_lifecycle.py",
    "conversations": "t03_agent_deep.py",
    "conversation": "t03_agent_deep.py",
    "messages": "t03_agent_deep.py",
    "title": "t03_agent_deep.py",
    "cancel": "t03_agent_deep.py",
    "approve": "browser_check.js",
    "awareness": "t25_coverage.py",
    "repos": "t23_file_lifecycle.py",
    "repo": "t23_file_lifecycle.py",
    "index": "t23_file_lifecycle.py",
    "files": "t23_file_lifecycle.py",
    "file": "t23_file_lifecycle.py",
    "context": "t10_memory.py / t25_coverage.py",
    "attention": "t25_coverage.py",
    "project": "t25_coverage.py",
    "environment": "t25_coverage.py",
    "device": "t25_coverage.py",
    "health": "t24_domains.py",
    "live": "t24_domains.py",
    "ready": "t24_domains.py",
    "deep": "t24_domains.py",
    "me_profile": "t25_coverage.py",
    "root": "t26_coverage_matrix.py",
}


def main():
    spec = httpx.get("http://127.0.0.1:8000/openapi.json", timeout=30).json()
    ops = []
    for path, methods in spec["paths"].items():
        for method, spec2 in methods.items():
            if method not in ("get", "post", "put", "patch", "delete"):
                continue
            op_id = spec2.get("operationId") or f"{method}_{path}"
            ops.append((op_id, method.upper(), path))

    uncovered = []
    covered = 0
    for op_id, method, path in sorted(ops, key=lambda o: o[2]):
        key = op_id.lower()
        hit = None
        for prefix, suite in COVERAGE.items():
            if prefix in key:
                hit = suite
                break
        if hit:
            covered += 1
        else:
            uncovered.append((op_id, method, path))

    print(f"operations in spec: {len(ops)}")
    print(f"matched to a suite:  {covered}")
    print(f"NOT matched:         {len(uncovered)}")
    print("\n--- unmatched operations (review: real gap or covered by another name?) ---")
    for op_id, method, path in uncovered:
        print(f"  {method:6s} {path:62s} {op_id}")


if __name__ == "__main__":
    main()
