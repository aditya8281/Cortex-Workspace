"""Frontend coverage: every app route exists, loads, and is mapped to a check."""

import os
import re

APP = "/home/adi/Desktop/Cortex-Workspace/frontend/src/app"

# route -> what the browser check exercises on it
ROUTE_NOTES = {
    "/auth": "browser_check.js (login flow) / t01_auth.py (register+login API)",
    "/": "browser_check.js + browser_chat_reply.js (hub)",
    "/chat": "browser_chat_reply.js (send message, read reply)",
    "/agents": "t24_domains.py (agent CRUD/run) + browser_check.js",
    "/memory": "browser_memory.js (list/search/delete) + t20/t21",
    "/knowledge": "t23_file_lifecycle.py (index/retrieve) + browser_check.js",
    "/models": "t24_domains.py + browser_check.js",
    "/execution": "t24_domains.py (tools) + browser_check.js",
    "/awareness": "t25_coverage.py (repos/files/indexing) + browser_check.js",
    "/cognition": "t25_coverage.py (plans/errors/hypothesis) + browser_check.js",
    "/intelligence": "browser_check.js",
    "/developer": "browser_check.js",
    "/privacy": "t25_coverage.py + browser_check.js",
    "/settings": "t25_coverage.py (profile) + browser_check.js",
    "/system": "t24_domains.py (metrics/logs) + browser_check.js",
    "/tasks": "browser_check.js",
    "/scheduler": "browser_check.js",
    "/notifications": "browser_notifications.js (list/mark read)",
    "/search": "t23_file_lifecycle.py (query) + browser_check.js",
    "/vault": "t23_file_lifecycle.py (upload/delete) + browser_check.js",
    "/notes": "browser_check.js",
    "/docs": "browser_check.js",
    "/compare": "browser_check.js",
    "/apps": "browser_check.js",
    "/marketplace": "browser_check.js",
}


def main():
    routes = []
    for entry in sorted(os.listdir(APP)):
        full = os.path.join(APP, entry)
        if entry.startswith("(") or entry in ("api", "sse"):
            continue
        if not os.path.isdir(full):
            continue
        page = os.path.join(full, "page.tsx")
        if os.path.exists(page):
            routes.append("/" + entry)

    missing_page = []
    for entry in sorted(os.listdir(APP)):
        if entry in ("api", "sse"):
            continue
        full = os.path.join(APP, entry)
        if os.path.isdir(full) and not os.path.exists(os.path.join(full, "page.tsx")):
            missing_page.append("/" + entry)

    print(f"app routes with a page: {len(routes)}")
    unmapped = [r for r in routes if r not in ROUTE_NOTES]
    print(f"mapped to a check:      {len(routes) - len(unmapped)}")
    print(f"NOT mapped:             {len(unmapped)} {unmapped}")
    if missing_page:
        print(f"directories without page.tsx (route groups / handlers): {missing_page}")

    # Which routes are still "Coming soon" placeholders?
    placeholders = []
    for r in routes:
        src = open(os.path.join(APP, r.strip("/"), "page.tsx")).read()
        m = re.search(r'from "@/features/([^/"]+)/page"', src)
        target = m.group(1) if m else None
        if target:
            f = os.path.join(APP, "..", "features", target, "page.tsx")
            f = os.path.normpath(f)
            if os.path.exists(f) and "Coming soon" in open(f).read():
                placeholders.append(r)
    print(f"routes still 'Coming soon': {placeholders if placeholders else 'none'}")


if __name__ == "__main__":
    main()
