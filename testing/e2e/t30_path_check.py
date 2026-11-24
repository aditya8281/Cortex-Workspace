"""Check every frontend API call against the live OpenAPI spec.

Extracts apiFetch()/fetch() path literals from the frontend, normalises
template interpolations to {x}, and matches them against the backend spec.
Paths the backend does not expose are real 404 bugs.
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
    spec_paths = [
        p[len("/api/v1") :] if p.startswith("/api/v1") else p for p in spec["paths"]
    ]
    bad = []
    ok = 0

    for fpath, text in sources():
        consts = constants(text)
        for method, raw, line in extract_calls(text):
            call = normalize(raw, consts)
            if not call:
                continue
            if any(shape_match(p, call) for p in spec_paths):
                ok += 1
                continue
            # websocket + sse routes are not in the REST spec
            if "/ws/" in call or call.startswith("/sse"):
                continue
            bad.append((fpath.replace(FRONTEND + "/", ""), line, raw, call))

    print(f"matched calls: {ok}")
    print(f"UNMATCHED calls: {len(bad)}\n")
    seen = set()
    for f, line, raw, call in sorted(bad):
        if (f, call) in seen:
            continue
        seen.add((f, call))
        print(f"  {f}:{line}  {raw}")
        print(f"      → /api/v1{call}")

    json.dump(
        [{"file": f, "line": ln, "raw": r, "normalized": c} for f, ln, r, c in bad],
        open("/home/adi/Desktop/Cortex-Workspace/testing/e2e/.frontend_bad_paths.json", "w"),
        indent=1,
    )


if __name__ == "__main__":
    main()
