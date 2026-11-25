"""Compact sweep of the remaining domains: agents, planning, workflows, models,
notifications, privacy, users, sync, confidence."""

import json
import sys
import time

sys.path.insert(0, "/home/adi/Desktop/Cortex-Workspace/testing/e2e")
from client import call, session_for  # noqa: E402

# The primary test account, with its own cookie jar (the shared cookie file
# may hold another account's cookies).
S = session_for("e2e_qa_20261123", "QaTest!20261123x")
RESULTS = []
import time as _t
MARK = f"ZEBRAFISH-DOMAIN-{int(_t.time())}"


def call2(method, path, sess=None, **kw):
    for attempt in range(6):
        r = call(method, path, sess or S, **kw)
        if r.status_code != 429 or attempt == 5:
            return r
        time.sleep(12)
    return r


def check(name, cond, detail=""):
    RESULTS.append((name, "PASS" if cond else "FAIL", detail))
    print(f"{'PASS' if cond else 'FAIL'}  {name}  {detail}")


def no5xx(name, r, expect=None):
    ok = r.status_code < 500 and (expect is None or r.status_code in expect)
    check(name, ok, f"status={r.status_code} body={r.text[:120]}")
    return r


print("[1] AGENTS")
r = no5xx("agents list", call2("GET", "/agents"))
agents = (r.json() or {}).get("agents") if r.status_code == 200 else None
check("agents list returns a list", isinstance(agents, list), f"n={len(agents) if isinstance(agents, list) else 'n/a'}")
r = call2("POST", "/agents", json_body={
    "name": f"{MARK} agent", "description": "e2e", "system_prompt": "You are a test agent."})
no5xx("agents create", r, expect=[200, 201])
aid = r.json().get("id") if r.status_code in (200, 201) else None
if aid:
    no5xx("agents get by id", call2("GET", f"/agents/{aid}"), expect=[200])
    no5xx("agents update", call2("PUT", f"/agents/{aid}", json_body={"name": f"{MARK} renamed"}), expect=[200])
    no5xx("agents runs list", call2("GET", "/agents/runs", params={"limit": 5}), expect=[200])
    no5xx("agents metrics", call2("GET", "/agents/metrics"), expect=[200])
    no5xx("agents delete", call2("DELETE", f"/agents/{aid}"), expect=[200, 204])
no5xx("agents create invalid", call2("POST", "/agents", json_body={"name": ""}), expect=[400, 422])
no5xx("agents get nonexistent", call2("GET", "/agents/99999999"), expect=[404])

print("\n[2] TOOLS")
r = no5xx("tools list", call2("GET", "/tools/list"), expect=[200])
check("tools list non-empty", len(r.json() or []) > 10, f"n={len(r.json() or [])}")
r = call2("POST", "/tools/execute", json_body={"tool_name": "current_datetime", "parameters": {}})
no5xx("tools execute", r, expect=[200])
check("tool execution returns output", bool((r.json() or {}).get("result")), f"body={r.text[:120]}")
no5xx("tools execute unknown", call2("POST", "/tools/execute", json_body={"tool_name": "nope", "parameters": {}}), expect=[404])
no5xx("tools stats", call2("GET", "/tools/stats"), expect=[200])

print("\n[3] PLANNING + WORKFLOWS")
r = call2("POST", "/planning/plan", json_body={"goal": f"{MARK} ship the thing", "max_steps": 3})
no5xx("planning create", r, expect=[200, 201])
pid = r.json().get("id") if r.status_code in (200, 201) else None
if pid:
    no5xx("planning get", call2("GET", f"/planning/plan/{pid}"), expect=[200])
    no5xx("planning next-steps", call2("GET", f"/planning/plan/{pid}/next-steps"), expect=[200])
    no5xx("planning cancel", call2("POST", f"/planning/plan/{pid}/cancel"), expect=[200, 404])
no5xx("planning list", call2("GET", "/planning/plans"), expect=[200])
r = call2("POST", "/workflows/create", json_body={"name": f"{MARK} flow", "steps": []})
no5xx("workflow create", r, expect=[200, 201])
wid = r.json().get("id") or (r.json().get("workflow") or {}).get("id") if r.status_code in (200, 201) else None
no5xx("workflows list", call2("GET", "/workflows/list"), expect=[200])
if wid:
    no5xx("workflow get", call2("GET", f"/workflows/{wid}"), expect=[200])
    no5xx("workflow cancel", call2("POST", f"/workflows/{wid}/cancel"), expect=[200, 404])

print("\n[4] MODELS")
for p in ("/models", "/models/installed", "/models/health", "/models/hardware", "/models/families", "/models/recommended"):
    no5xx(f"models {p}", call2("GET", p), expect=[200])
no5xx("models downloads history", call2("GET", "/models/downloads/history"), expect=[200])
no5xx("models downloads queue", call2("GET", "/models/downloads/queue"), expect=[200])

print("\n[5] NOTIFICATIONS")
r = no5xx("notifications list", call2("GET", "/notifications"), expect=[200])
notifs = r.json() if r.status_code == 200 else {}
check("notifications list shape", isinstance(notifs, dict) and "notifications" in notifs, f"body={r.text[:120]}")
no5xx("notifications read-all", call2("POST", "/notifications/read-all"), expect=[200])

print("\n[6] SYSTEM / SYNC / CONFIDENCE")
for p in ("/system/logs", "/system/metrics", "/metrics", "/health/ready"):
    no5xx(f"system {p}", call2("GET", p), expect=[200])
no5xx("sync status", call2("GET", "/sync/status"), expect=[200])
no5xx("confidence estimate", call2("POST", "/confidence/estimate", json_body={"value": 0.8}), expect=[200, 400, 422])

print("\n[7] PRIVACY + PROFILE")
r = call2("GET", "/me/profile")
no5xx("me profile get", r, expect=[200])
r = call2("PUT", "/me/profile", json_body={"full_name": "E2E QA Tester", "bio": "e2e bio"})
no5xx("me profile update", r, expect=[200])
check("profile update persisted", "e2e bio" in call2("GET", "/me/profile").text, "")
no5xx("privacy consent check", call2("GET", "/privacy/consent/check", params={"consent_type": "data_processing"}), expect=[200])
no5xx("privacy audit logs", call2("GET", "/privacy/audit/logs"), expect=[200])
no5xx("privacy access roles", call2("GET", "/privacy/access-control/roles"), expect=[200])
no5xx("privacy models settings", call2("GET", "/privacy/models/settings"), expect=[200])
no5xx("privacy export create", call2("POST", "/privacy/export/create", json_body={}), expect=[200, 201, 400, 422])

print("\n[8] USER ISOLATION")
# The first account on a fresh database is an admin, so use the second
# (regular) account for the isolation checks.
s_nonadmin = session_for("e2e_qa_iso_b", "QaTest!20261123x")
r = call2("GET", "/users", s_nonadmin)
no5xx("users list is admin-only", r, expect=[403])
check("non-admin cannot list users", r.status_code == 403, f"status={r.status_code}")

r_admin = call2("GET", "/users")
check("admin can list users", r_admin.status_code == 200, f"status={r_admin.status_code}")
users = r.json() if r.status_code == 200 else []
lst = users.get("users") if isinstance(users, dict) else users
mine = [u for u in (lst or []) if u.get("id") == 14]
others = [u for u in (lst or []) if u.get("id") != 14]
print(f"   (users visible: {len(lst or [])}, mine={len(mine)}, others={len(others)})")
check("users list does not leak other users' emails", not any("email" in u for u in (others or [])), f"others={len(others)}")
if others:
    oid = others[0]["id"]
    r = call2("GET", f"/users/{oid}", s_nonadmin)
    check("non-admin cannot read another user profile", r.status_code in (403, 404), f"status={r.status_code}")
    r = call2("PUT", f"/users/{oid}", s_nonadmin, json_body={"full_name": "hacked"})
    check("non-admin cannot modify another user", r.status_code in (403, 404), f"status={r.status_code}")

print("\n=== SUMMARY ===")
for n, st, d in RESULTS:
    if st == "FAIL":
        print(f"{st}  {n}  {d}")
fails = [r for r in RESULTS if r[1] == "FAIL"]
print(f"\n{len(RESULTS) - len(fails)}/{len(RESULTS)} passed")
sys.exit(1 if fails else 0)
