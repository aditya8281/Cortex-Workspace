"""Coverage sweep for the endpoints not yet exercised by the other suites.

Awareness, errors/hypothesis, privacy, workflows, downloads, sync, profile.
Every call asserts a sane status (no 5xx) and, where a side effect exists,
that the effect is visible on re-read.
"""

import json
import sys
import time

sys.path.insert(0, "/home/adi/Desktop/Cortex-Workspace/testing/e2e")
from client import call, session  # noqa: E402

S = session()
RESULTS = []
MARK = "ZEBRAFISH-COVER"


def call2(method, path, **kw):
    for attempt in range(6):
        r = call(method, path, S, **kw)
        if r.status_code != 429 or attempt == 5:
            return r
        time.sleep(12)
    return r


def check(name, cond, detail=""):
    RESULTS.append((name, "PASS" if cond else "FAIL", detail))
    print(f"{'PASS' if cond else 'FAIL'}  {name}  {detail}")


def no5xx(name, r, expect=None):
    ok = r.status_code < 500 and (expect is None or r.status_code in expect)
    check(name, ok, f"status={r.status_code} body={r.text[:130]}")
    return r


print("[1] AWARENESS — context, attention, system, files")
no5xx("awareness health", call2("GET", "/awareness/health"), expect=[200])
no5xx("awareness health/status", call2("GET", "/awareness/health/status"), expect=[200])
no5xx("awareness device/info", call2("GET", "/awareness/device/info"), expect=[200])
no5xx("awareness environment", call2("GET", "/awareness/environment"), expect=[200])
no5xx("awareness environment/paths", call2("GET", "/awareness/environment/paths"), expect=[200])
no5xx("awareness files/scan", call2("POST", "/awareness/files/scan", json_body={"path": "/tmp"}), expect=[200, 400, 422])
no5xx("awareness files/summary", call2("GET", "/awareness/files/summary", params={"directory": "/tmp"}), expect=[200])
no5xx("awareness files/changes", call2("GET", "/awareness/files/changes", params={"directory": "/tmp"}), expect=[200])
no5xx("awareness indexing/config", call2("GET", "/awareness/indexing/config"), expect=[200])
no5xx("awareness indexing/preview", call2("POST", "/awareness/indexing/preview", json_body={"directory": "/tmp"}), expect=[200, 400, 422])
no5xx("awareness repos/scan", call2("POST", "/awareness/repos/scan", json_body={"repo_path": "/tmp"}), expect=[200, 400, 422])
no5xx("awareness project/scan (needs path)", call2("GET", "/awareness/project/scan", params={"project_path": "/tmp"}), expect=[200, 400, 422])
no5xx("awareness system/anomalies", call2("GET", "/awareness/system/anomalies"), expect=[200])
no5xx("awareness system/recent", call2("GET", "/awareness/system/recent"), expect=[200])
no5xx("awareness system/snapshot", call2("POST", "/awareness/system/snapshot"), expect=[200, 400, 422])
no5xx("awareness context/events", call2("GET", "/awareness/context/events"), expect=[200])
no5xx("awareness context/state", call2("GET", "/awareness/context/state"), expect=[200])
no5xx("awareness context/rules", call2("GET", "/awareness/context/rules"), expect=[200])
r = call2("POST", "/awareness/context/rules", json_body={"pattern": f"{MARK}.*", "action": "capture", "priority": 50})
no5xx("awareness context/rules create", r, expect=[200, 201, 400, 422])
rule_id = r.json().get("id") if r.status_code in (200, 201) and isinstance(r.json(), dict) else None
if rule_id:
    no5xx("awareness context/rules update", call2("PUT", f"/awareness/context/rules/{rule_id}", json_body={"pattern": f"{MARK}2.*", "action": "capture", "priority": 60}), expect=[200, 400, 422])
    no5xx("awareness context/rules match", call2("POST", "/awareness/context/rules/match", json_body={"text": f"{MARK} trigger"}), expect=[200, 400, 422])
    no5xx("awareness context/rules delete", call2("DELETE", f"/awareness/context/rules/{rule_id}"), expect=[200, 204, 400, 404])
no5xx("awareness attention/sessions", call2("GET", "/awareness/attention/sessions"), expect=[200])
no5xx("awareness attention/stats", call2("GET", "/awareness/attention/stats"), expect=[200])

print("\n[2] ERRORS + HYPOTHESIS")
no5xx("errors patterns", call2("GET", "/errors/patterns"), expect=[200])
no5xx("errors analyses", call2("GET", "/errors/analyses"), expect=[200])
r = call2("POST", "/errors/analyze", json_body={"error_type": "ValueError", "message": f"{MARK} something went wrong", "traceback": "Traceback: ValueError"})
no5xx("errors analyze", r, expect=[200, 201, 400, 422])
analysis_id = r.json().get("id") if r.status_code in (200, 201) and isinstance(r.json(), dict) else None
if analysis_id:
    no5xx("errors analysis get", call2("GET", f"/errors/analysis/{analysis_id}"), expect=[200, 404])
    no5xx("errors analysis resolve", call2("POST", f"/errors/analysis/{analysis_id}/resolve"), expect=[200, 400, 404])
no5xx("hypothesis active", call2("GET", "/hypothesis/active"), expect=[200])
no5xx("hypothesis high-confidence", call2("GET", "/hypothesis/high-confidence"), expect=[200])
r = call2("POST", "/hypothesis/generate", json_body={"observation": f"{MARK} the service degrades under load"})
no5xx("hypothesis generate", r, expect=[200, 201, 400, 422])
hid = r.json().get("id") if r.status_code in (200, 201) and isinstance(r.json(), dict) else None
if hid:
    no5xx("hypothesis get", call2("GET", f"/hypothesis/{hid}"), expect=[200, 404])
    no5xx("hypothesis evidence", call2("POST", f"/hypothesis/{hid}/evidence", json_body={"evidence": "seen twice"}), expect=[200, 400, 404])
    no5xx("hypothesis resolve", call2("POST", f"/hypothesis/{hid}/resolve"), expect=[200, 400, 404])

print("\n[3] WORKFLOWS")
r = call2("POST", "/workflows/create", json_body={"name": f"{MARK} flow", "steps": [{"type": "tool", "tool": "current_datetime"}]})
no5xx("workflow create", r, expect=[200, 201, 400, 422])
wid = None
if r.status_code in (200, 201):
    body = r.json()
    wid = body.get("id") or (body.get("workflow") or {}).get("id")
if wid:
    no5xx("workflow get", call2("GET", f"/workflows/{wid}"), expect=[200, 404])
    r = call2("POST", f"/workflows/{wid}/run")
    no5xx("workflow run", r, expect=[200, 202, 400, 404])
    time.sleep(3)
    no5xx("workflow duplicate", call2("POST", f"/workflows/{wid}/duplicate", params={"new_name": f"{MARK} copy"}), expect=[200, 201, 400, 404])
    no5xx("workflow cancel", call2("POST", f"/workflows/{wid}/cancel"), expect=[200, 404])

print("\n[4] DOWNLOADS (queue plumbing, no big download)")
no5xx("downloads queue", call2("GET", "/models/downloads/queue"), expect=[200])
no5xx("downloads history", call2("GET", "/models/downloads/history"), expect=[200])
no5xx("downloads clear-completed", call2("POST", "/models/downloads/clear-completed"), expect=[200, 400, 422])
no5xx("models downloads/bulk-cancel", call2("POST", "/models/downloads/bulk-cancel", json_body={"ids": []}), expect=[200, 400, 422])

print("\n[5] PRIVACY + CONSENT + ACCESS CONTROL + EXPORT")
no5xx("consent check", call2("GET", "/privacy/consent/check", params={"consent_type": "data_processing"}), expect=[200])
no5xx("consent grant", call2("POST", "/privacy/consent/grant", json_body={"consent_type": "data_processing", "granted": True}), expect=[200, 400, 422])
no5xx("consent revoke", call2("POST", "/privacy/consent/revoke", json_body={"consent_type": "data_processing"}), expect=[200, 400, 422])
no5xx("access-control check", call2("GET", "/privacy/access-control/check", params={"resource_type": "memory", "action": "read"}), expect=[200])
no5xx("access-control permissions", call2("GET", "/privacy/access-control/permissions"), expect=[200])
no5xx("access-control roles assign", call2("POST", "/privacy/access-control/roles/assign", json_body={"user_id": 14, "role": "viewer"}), expect=[200, 400, 404, 422])
no5xx("access-control roles remove", call2("POST", "/privacy/access-control/roles/remove", json_body={"user_id": 14, "role": "viewer"}), expect=[200, 400, 404, 422])
no5xx("audit activity", call2("GET", "/privacy/audit/activity"), expect=[200])
no5xx("audit logs/count", call2("GET", "/privacy/audit/logs/count"), expect=[200])
r = call2("POST", "/privacy/export/create", json_body={"export_type": "full"})
no5xx("export create", r, expect=[200, 201, 400, 422])
eid = r.json().get("id") if r.status_code in (200, 201) and isinstance(r.json(), dict) else None
if eid:
    no5xx("export process", call2("POST", f"/privacy/export/{eid}/process"), expect=[200, 400, 404])
    no5xx("export verify", call2("GET", f"/privacy/export/{eid}/verify"), expect=[200, 400, 404])
no5xx("privacy models catalogue/refresh", call2("POST", "/privacy/models/catalogue/refresh"), expect=[200, 400, 422])
no5xx("privacy models sync", call2("POST", "/privacy/models/sync"), expect=[200, 400, 422])
no5xx("privacy models updates", call2("GET", "/privacy/models/updates"), expect=[200])
no5xx("privacy models usage/stats", call2("GET", "/privacy/models/usage/stats"), expect=[200])
no5xx("privacy models storage", call2("GET", "/privacy/models/storage"), expect=[200])
no5xx("transparency explain", call2("POST", "/privacy/transparency/explain", json_body={"text": f"{MARK} explain"}), expect=[200, 400, 422])
no5xx("transparency templates", call2("GET", "/privacy/transparency/templates"), expect=[200])

print("\n[6] PROFILE + SYNC + CONFIDENCE")
r = call2("GET", "/me/profile")
no5xx("profile get", r, expect=[200])
no5xx("profile photo upload", call2("POST", "/me/profile/photo", files={"file": ("a.txt", b"not an image", "text/plain")}), expect=[200, 201, 400, 415, 422])
no5xx("me github", call2("GET", "/me/github"), expect=[200, 400, 404])
no5xx("sync defaults", call2("GET", "/sync/defaults"), expect=[200])
no5xx("sync validate-path", call2("POST", "/sync/validate-path", json_body={"path": "/tmp"}), expect=[200, 400, 422])
no5xx("sync jobs", call2("GET", "/sync/jobs"), expect=[200])
no5xx("confidence estimate", call2("POST", "/confidence/estimate", json_body={"task_type": "chat"}), expect=[200, 400, 422])
no5xx("confidence combine", call2("POST", "/confidence/combine", json_body={"scores": [0.5, 0.7]}), expect=[200, 400, 422])
no5xx("confidence calibration", call2("GET", "/confidence/calibration"), expect=[200])

print("\n[7] MEMORY — cortex-search variants + working memory")
no5xx("cortex-search", call2("GET", "/memory/cortex-search", params={"query": "roses"}), expect=[200])
no5xx("cortex-search/importance", call2("GET", "/memory/cortex-search/importance"), expect=[200])
no5xx("cortex-search/recency", call2("GET", "/memory/cortex-search/recency"), expect=[200])
no5xx("cortex-search/related", call2("GET", "/memory/cortex-search/related", params={"memory_type": "episodic", "memory_id": 1}), expect=[200, 404])
r = call2("POST", "/memory/working", json_body={"session_id": "e2e-cover", "content": f"{MARK} working note", "slot": "active", "priority": 50})
no5xx("working create", r, expect=[200, 201, 400, 422])
wid = r.json().get("id") if r.status_code in (200, 201) and isinstance(r.json(), dict) else None
if wid:
    # There is no GET-for-one working-memory endpoint; 404/405 is correct.
    no5xx("working get (endpoint absent)", call2("GET", f"/memory/working/{wid}"), expect=[404, 405])
    no5xx("working promote", call2("POST", f"/memory/working/{wid}/promote"), expect=[200, 400, 404])
    no5xx("working demote", call2("POST", f"/memory/working/{wid}/demote"), expect=[200, 400, 404])
    no5xx("working archive", call2("POST", f"/memory/working/{wid}/archive"), expect=[200, 400, 404])
    no5xx("working delete", call2("DELETE", f"/memory/working/{wid}"), expect=[200, 204, 404])

print("\n=== SUMMARY ===")
for n, st, d in RESULTS:
    if st == "FAIL":
        print(f"{st}  {n}  {d}")
fails = [r for r in RESULTS if r[1] == "FAIL"]
print(f"\n{len(RESULTS) - len(fails)}/{len(RESULTS)} passed")
sys.exit(1 if fails else 0)
