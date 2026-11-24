"""Forward audit: which backend operations have no frontend call?

Walks the live OpenAPI spec and, for every (method, path), looks for a
frontend apiFetch()/fetch() call with a matching path shape AND method.
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import httpx
from audit_paths import FRONTEND, constants, extract_calls, normalize, shape_match, sources

BACKEND = os.environ.get("CORTEX_BASE", "http://localhost:8000")


def main():
    spec = httpx.get(f"{BACKEND}/openapi.json", timeout=30).json()

    calls = []  # (method, normalized_path)
    for fpath, text in sources():
        consts = constants(text)
        for method, raw, _line in extract_calls(text):
            path = normalize(raw, consts)
            if not path:
                continue
            calls.append((method, path))

    uncovered, covered, total = [], 0, 0
    for path, methods in spec["paths"].items():
        rel = path[len("/api/v1") :] if path.startswith("/api/v1") else path
        for method, s in methods.items():
            if method not in ("get", "post", "put", "patch", "delete"):
                continue
            total += 1
            hit = any(
                shape_match(rel, cpath) and cmethod == method.upper()
                for cmethod, cpath in calls
            )
            if hit:
                covered += 1
            else:
                uncovered.append(
                    {
                        "method": method.upper(),
                        "path": path,
                        "summary": s.get("summary", ""),
                    }
                )

    print(f"backend operations: {total}")
    print(f"covered by frontend: {covered}")
    print(f"NO frontend call: {len(uncovered)}\n")
    for u in uncovered:
        print(f"  {u['method']:6s} {u['path']:58s} {u['summary'][:44]}")

    json.dump(
        uncovered,
        open("/home/adi/Desktop/Cortex-Workspace/testing/e2e/.backend_no_frontend.json", "w"),
        indent=1,
    )


if __name__ == "__main__":
    main()
