"""T10 — Memory subsystem end-to-end validation (agent: memory domain).

Usage: uv run python testing/e2e/t10_memory.py [phase ...]
Phases: crud working graph search ctx know forget job iso
"""

from __future__ import annotations

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from client import call as _call  # noqa: E402
from client import session  # noqa: E402


def call(*a, **kw):
    """Call the API, waiting out the global rate limit on bursts."""
    for attempt in range(6):
        r = _call(*a, **kw)
        if r.status_code != 429 or attempt == 5:
            return r
        time.sleep(12)
    return r

S = session()
RESULTS: list[tuple] = []
FAILURES: list[str] = []

# Unique marker so we can find our own rows in the DB / responses.
MARK = "ZEBRAFISH"
OTHER_USER_ID = 1  # a user id that is definitely NOT 14


def rec(ep, method, path, status, persisted, note=""):
    RESULTS.append((ep, method, path, status, persisted, note))
    server_error = isinstance(status, int) and status >= 500
    flag = "!!" if server_error else ("~~" if persisted == "no" else "  ")
    print(f"{flag} {status} {method:6s} {path:58s} persist={persisted} {note}")


def j(r):
    try:
        return r.json()
    except Exception:
        return {"_raw": r.text[:400]}


def check(ep, method, path, r, persisted="?", note=""):
    rec(ep, method, path, r.status_code, persisted, note)
    return j(r)


# ---------------------------------------------------------------- phase crud
def phase_crud():
    # --- /memory POST ---
    body = {
        "title": f"{MARK} knowledge title",
        "content": f"{MARK} the user prefers dark mode and vim keybindings",
        "category": "note",
        "source_path": "/tmp/notes.md",
        "tags": [MARK, "prefs"],
    }
    r = call("POST", "/memory", S, json_body=body)
    d = check("memory", "POST", "/memory", r)
    eid = None
    if r.status_code in (200, 201):
        e = d.get("entry", {})
        eid = e.get("id")
        ok = MARK in json.dumps(d)
        rec("memory", "POST", "/memory", r.status_code, "yes" if ok else "no",
            f"entry.id={eid} contains_marker={ok}")
    else:
        FAILURES.append(f"POST /memory -> {r.status_code} {d}")

    # --- /memory GET list ---
    r = call("GET", "/memory", S, params={"limit": 50})
    d = check("memory", "GET", "/memory", r, "yes" if MARK in r.text else "no",
              "list contains marker")

    # --- /memory GET one ---
    if eid:
        r = call("GET", f"/memory/{eid}", S)
        d = check("memory", "GET", f"/memory/{eid}", r,
                  "yes" if MARK in r.text else "no", "get by id")

        # --- /memory PUT (update) ---
        r = call("PUT", f"/memory/{eid}", S, json_body={"title": f"{MARK} updated title",
                                                        "content": f"{MARK} updated content about kubernetes"})
        d = check("memory", "PUT", f"/memory/{eid}", r,
                  "yes" if "updated" in r.text else "no", "update")

    # --- invalid: missing title ---
    r = call("POST", "/memory", S, json_body={"content": "no title here"})
    rec("memory", "POST", "/memory(invalid)", r.status_code, "n/a",
        "missing title -> expect 422")
    if r.status_code >= 500:
        FAILURES.append(f"POST /memory invalid -> {r.status_code}")

    # --- invalid: bad category ---
    r = call("POST", "/memory", S, json_body={"title": "x", "content": "y", "category": "bogus"})
    rec("memory", "POST", "/memory(invalid cat)", r.status_code, "n/a", "bad category")
    if r.status_code >= 500:
        FAILURES.append(f"POST /memory bad category -> {r.status_code}")

    # --- invalid: nonexistent id ---
    r = call("GET", "/memory/99999999", S)
    rec("memory", "GET", "/memory/99999999", r.status_code, "n/a", "nonexistent id")
    if r.status_code >= 500:
        FAILURES.append(f"GET /memory/99999999 -> {r.status_code}")

    # --- invalid: wrong type id ---
    r = call("GET", "/memory/not-an-int", S)
    rec("memory", "GET", "/memory/not-an-int", r.status_code, "n/a", "wrong type id")
    if r.status_code >= 500:
        FAILURES.append(f"GET /memory/not-an-int -> {r.status_code}")

    # --- /memory DELETE ---
    if eid:
        r = call("DELETE", f"/memory/{eid}", S)
        check("memory", "DELETE", f"/memory/{eid}", r, "yes" if r.status_code in (200, 204) else "no")
        r = call("GET", f"/memory/{eid}", S)
        rec("memory", "GET", f"/memory/{eid}(after del)", r.status_code, "yes",
            f"gone={r.status_code == 404}")

    # --- /episodic ---
    epbody = {
        "content": f"{MARK} deployed the payment service to production on friday",
        "context": {"source": "manual", "trigger": "e2e"},
        "emotion": "confident",
        "importance": 0.8,
    }
    r = call("POST", "/memory/episodic", S, json_body=epbody)
    d = check("episodic", "POST", "/memory/episodic", r, "yes" if MARK in r.text else "no")
    epid = d.get("id") if isinstance(d, dict) else None

    r = call("GET", "/memory/episodic", S, params={"limit": 50})
    d = check("episodic", "GET", "/memory/episodic", r, "yes" if MARK in r.text else "no")

    if epid:
        r = call("GET", f"/memory/episodic/{epid}", S)
        d = check("episodic", "GET", f"/memory/episodic/{epid}", r,
                  "yes" if MARK in r.text else "no")
        r = call("PATCH", f"/memory/episodic/{epid}", S,
                 json_body={"emotion": "relieved", "importance": 0.95})
        d = check("episodic", "PATCH", f"/memory/episodic/{epid}", r,
                  "yes" if j(r).get("emotion") == "relieved" else "no", "patch emotion")

    # episodic search — needs to actually FIND it
    r = call("GET", "/memory/episodic/search", S, params={"query": "payment service production"})
    d = check("episodic", "GET", "/memory/episodic/search", r,
              "yes" if MARK in r.text else "no", f"count={j(r).get('count')}")

    r = call("POST", "/memory/episodic", S, json_body={"content": ""})
    rec("episodic", "POST", "/memory/episodic(invalid)", r.status_code, "n/a", "empty content")
    if r.status_code >= 500:
        FAILURES.append("POST episodic empty content 500")

    r = call("GET", "/memory/episodic/99999999", S)
    rec("episodic", "GET", "/memory/episodic/99999999", r.status_code, "n/a", "nonexistent")
    if r.status_code >= 500:
        FAILURES.append("GET episodic/99999999 -> 500")

    # --- /semantic ---
    sembody = {
        "content": f"{MARK} the postgres cluster runs on port 5435 in production",
        "category": "fact",
        "source": "runbook",
    }
    r = call("POST", "/memory/semantic", S, json_body=sembody)
    d = check("semantic", "POST", "/memory/semantic", r, "yes" if MARK in r.text else "no")
    semid = d.get("id") if isinstance(d, dict) else None

    r = call("GET", "/memory/semantic", S, params={"limit": 50})
    d = check("semantic", "GET", "/memory/semantic", r, "yes" if MARK in r.text else "no")

    r = call("GET", "/memory/semantic/categories", S)
    d = check("semantic", "GET", "/memory/semantic/categories", r,
              "yes" if MARK in json.dumps(d) or any(
                  c.get("category") == "fact" for c in d if isinstance(c, dict)) else "no",
              "categories include fact")

    if semid:
        r = call("GET", f"/memory/semantic/{semid}", S)
        d = check("semantic", "GET", f"/memory/semantic/{semid}", r,
                  "yes" if MARK in r.text else "no")
        r = call("PATCH", f"/memory/semantic/{semid}", S, json_body={"category": "rule"})
        d = check("semantic", "PATCH", f"/memory/semantic/{semid}", r,
                  "yes" if j(r).get("category") == "rule" else "no", "patch category")

    r = call("GET", "/memory/semantic/search", S, params={"query": "postgres cluster port"})
    d = check("semantic", "GET", "/memory/semantic/search", r,
              "yes" if MARK in r.text else "no", f"count={j(r).get('count')}")

    r = call("POST", "/memory/semantic", S, json_body={"content": "x", "category": 12345})
    rec("semantic", "POST", "/memory/semantic(invalid)", r.status_code, "n/a", "wrong type category")
    if r.status_code >= 500:
        FAILURES.append("POST semantic wrong type -> 500")

    r = call("PATCH", "/memory/semantic/99999999", S, json_body={"category": "fact"})
    rec("semantic", "PATCH", "/memory/semantic/99999999", r.status_code, "n/a", "nonexistent")
    if r.status_code >= 500:
        FAILURES.append("PATCH semantic/99999999 -> 500")

    # --- /long-term-memory ---
    ltm = {
        "category": "fact",
        "title": f"{MARK} decision record",
        "content": f"{MARK} we chose Postgres over MongoDB for durability",
        "source": "adr-001",
        "tags": ["adr", MARK],
    }
    r = call("POST", "/memory/long-term-memory", S, json_body=ltm)
    d = check("ltm", "POST", "/memory/long-term-memory", r)
    ltm_id = d.get("id") if isinstance(d, dict) else None

    r = call("GET", "/memory/long-term-memory", S)
    d = check("ltm", "GET", "/memory/long-term-memory", r, "yes" if MARK in r.text else "no")
    r = call("GET", "/memory/long-term-memory", S, params={"category": "fact"})
    d = check("ltm", "GET", "/memory/long-term-memory?cat", r,
              "yes" if MARK in r.text else "no")
    r = call("GET", "/memory/long-term-memory/stats", S)
    d = check("ltm", "GET", "/memory/long-term-memory/stats", r, "yes" if j(r).get("total", 0) >= 1 else "no",
              f"total={j(r).get('total')}")

    if ltm_id:
        r = call("POST", f"/memory/long-term-memory/{ltm_id}/reinforce", S)
        d = check("ltm", "POST", f"/memory/long-term-memory/{ltm_id}/reinforce", r,
                  "yes" if isinstance(j(r).get("confidence"), (int, float)) and j(r)["confidence"] > 0 else "no",
                  f"confidence={j(r).get('confidence')}")

    r = call("POST", "/memory/long-term-memory", S, json_body={"title": "no category"})
    rec("ltm", "POST", "/memory/long-term-memory(invalid)", r.status_code, "n/a", "missing category")
    if r.status_code >= 500:
        FAILURES.append("POST ltm invalid -> 500")

    r = call("POST", "/memory/long-term-memory/99999999/reinforce", S)
    rec("ltm", "POST", "/memory/long-term-memory/99999999/reinforce", r.status_code, "n/a", "nonexistent")
    if r.status_code >= 500:
        FAILURES.append("POST ltm reinforce 99999999 -> 500")

    return {"epid": epid, "semid": semid, "ltm_id": ltm_id}


# ------------------------------------------------------------- phase working
def phase_working():
    sid = f"{MARK}-session-001"
    r = call("POST", "/memory/working", S, json_body={
        "session_id": sid, "content": f"{MARK} user is debugging the qdrant reindex",
        "slot": "active", "priority": 70})
    d = check("working", "POST", "/memory/working", r, "yes" if MARK in r.text else "no")
    wid = d.get("id") if isinstance(d, dict) else None

    r = call("POST", "/memory/working", S, json_body={
        "session_id": sid, "content": f"{MARK} buffer item about redis eviction policy",
        "slot": "buffer", "priority": 10})
    d2 = check("working", "POST", "/memory/working(buffer)", r, "yes" if MARK in r.text else "no")
    wid2 = d2.get("id") if isinstance(d2, dict) else None

    r = call("GET", "/memory/working", S, params={"session_id": sid})
    d = check("working", "GET", "/memory/working", r, "yes" if MARK in r.text else "no",
              f"count={j(r).get('total')}")
    r = call("GET", "/memory/working", S, params={"session_id": sid, "slot": "buffer"})
    d = check("working", "GET", "/memory/working?slot", r,
              "yes" if all(i["slot"] == "buffer" for i in (j(r).get("memories") or [])) else "no")

    r = call("GET", f"/memory/working/session/{sid}/summary", S)
    d = check("working", "GET", f"/memory/working/session/{sid}/summary", r,
              "yes" if j(r).get("total_items", 0) >= 2 else "no", json.dumps(j(r)))

    if wid2:
        r = call("POST", f"/memory/working/{wid2}/promote", S)
        check("working", "POST", f"/memory/working/{wid2}/promote", r)
        r = call("GET", "/memory/working", S, params={"session_id": sid, "slot": "active"})
        d = check("working", "GET", "/memory/working (after promote)", r,
                  "yes" if any(i["id"] == wid2 and i["slot"] == "active" for i in (j(r).get("memories") or [])) else "no")

        r = call("POST", f"/memory/working/{wid2}/demote", S)
        check("working", "POST", f"/memory/working/{wid2}/demote", r)
        r = call("GET", "/memory/working", S, params={"session_id": sid, "slot": "buffer"})
        d = check("working", "GET", "/memory/working (after demote)", r,
                  "yes" if any(i["id"] == wid2 and i["slot"] == "buffer" for i in (j(r).get("memories") or [])) else "no")

        r = call("POST", f"/memory/working/{wid2}/archive", S)
        check("working", "POST", f"/memory/working/{wid2}/archive", r)
        r = call("GET", "/memory/working", S, params={"session_id": sid, "slot": "archive"})
        d = check("working", "GET", "/memory/working (after archive)", r,
                  "yes" if any(i["id"] == wid2 and i["slot"] == "archive" for i in (j(r).get("memories") or [])) else "no")

    # invalid
    r = call("POST", "/memory/working", S, json_body={"session_id": sid})
    rec("working", "POST", "/memory/working(invalid)", r.status_code, "n/a", "missing content")
    if r.status_code >= 500:
        FAILURES.append("POST working invalid -> 500")
    r = call("POST", "/memory/working", S, json_body={"session_id": sid, "content": "x", "slot": "bogus"})
    rec("working", "POST", "/memory/working(invalid slot)", r.status_code, "n/a", "bad slot")
    if r.status_code >= 500:
        FAILURES.append("POST working bad slot -> 500")
    r = call("POST", "/memory/working/99999999/promote", S)
    rec("working", "POST", "/memory/working/99999999/promote", r.status_code, "n/a", "nonexistent")
    if r.status_code >= 500:
        FAILURES.append("POST working promote 99999999 -> 500")
    r = call("GET", "/memory/working", S)
    rec("working", "GET", "/memory/working(no session_id)", r.status_code, "n/a", "missing required param")
    if r.status_code >= 500:
        FAILURES.append("GET working no session_id -> 500")

    # cleanup: clear session
    r = call("DELETE", f"/memory/working/session/{sid}", S)
    d = check("working", "DELETE", f"/memory/working/session/{sid}", r, "yes")
    r = call("GET", "/memory/working", S, params={"session_id": sid})
    d = check("working", "GET", f"/memory/working (after clear)", r,
              "yes" if j(r).get("total") == 0 else "no", f"total={j(r).get('total')}")

    # delete individual
    if wid:
        r = call("DELETE", f"/memory/working/{wid}", S)
        rec("working", "DELETE", f"/memory/working/{wid}", r.status_code, "yes")
    r = call("DELETE", "/memory/working/99999999", S)
    rec("working", "DELETE", "/memory/working/99999999", r.status_code, "n/a", "nonexistent")
    if r.status_code >= 500:
        FAILURES.append("DELETE working/99999999 -> 500")


# ---------------------------------------------------------------- phase graph
def phase_graph(epid, semid):
    r = call("POST", "/memory/graph/node", S, json_body={
        "memory_type": "episodic", "memory_id": epid, "label": f"{MARK} epi node"})
    d = check("graph", "POST", "/memory/graph/node", r, "yes" if MARK in r.text else "no")
    n1 = d.get("id") if isinstance(d, dict) else None

    r = call("POST", "/memory/graph/node", S, json_body={
        "memory_type": "semantic", "memory_id": semid, "label": f"{MARK} sem node"})
    d = check("graph", "POST", "/memory/graph/node(2)", r, "yes" if MARK in r.text else "no")
    n2 = d.get("id") if isinstance(d, dict) else None

    r = call("POST", "/memory/graph/node", S, json_body={
        "memory_type": "episodic", "memory_id": epid, "label": f"{MARK} dup node"})
    d = check("graph", "POST", "/memory/graph/node(dup)", r,
              "yes" if j(r).get("id") == n1 else "no", f"idempotent id={j(r).get('id')} expected={n1}")

    r = call("POST", "/memory/graph/edge", S, json_body={
        "source_id": n1, "target_id": n2, "edge_type": "related_to", "weight": 0.6})
    d = check("graph", "POST", "/memory/graph/edge", r)
    eid = d.get("id") if isinstance(d, dict) else None

    r = call("GET", f"/memory/graph/node/{n1}/connections", S)
    d = check("graph", "GET", f"/memory/graph/node/{n1}/connections", r,
              "yes" if len(j(r).get("connections") or []) >= 1 else "no",
              f"conns={len(j(r).get('connections') or [])}")

    r = call("GET", f"/memory/graph/path/{n1}/{n2}", S)
    d = check("graph", "GET", f"/memory/graph/path/{n1}/{n2}", r,
              "yes" if len(j(r).get("path") or []) >= 2 else "no", f"len={j(r).get('length')}")

    r = call("GET", "/memory/graph/stats", S)
    d = check("graph", "GET", "/memory/graph/stats", r, "yes" if j(r).get("total_nodes", 0) >= 2 else "no",
              f"nodes={j(r).get('total_nodes')} edges={j(r).get('total_edges')}")

    r = call("GET", "/memory/graph/strongest", S)
    d = check("graph", "GET", "/memory/graph/strongest", r,
              "yes" if len(d) >= 1 else "no", f"n={len(d) if isinstance(d, list) else '?'}")

    if eid:
        r = call("POST", f"/memory/graph/edge/{eid}/strengthen", S, params={"amount": 0.2})
        d = check("graph", "POST", f"/memory/graph/edge/{eid}/strengthen", r,
                  "yes" if j(r).get("weight", 0) > 0.6 else "no", f"weight={j(r).get('weight')}")

    # invalid cases
    r = call("POST", "/memory/graph/node", S, json_body={"memory_type": "bogus", "memory_id": 1, "label": "x"})
    rec("graph", "POST", "/memory/graph/node(invalid)", r.status_code, "n/a", "bad memory_type")
    if r.status_code >= 500:
        FAILURES.append("POST graph node invalid -> 500")
    r = call("POST", "/memory/graph/edge", S, json_body={
        "source_id": n1, "target_id": n1, "edge_type": "self"})
    rec("graph", "POST", "/memory/graph/edge(self)", r.status_code, "n/a", "self loop")
    if r.status_code >= 500:
        FAILURES.append("POST graph edge self-loop -> 500")
    r = call("POST", "/memory/graph/edge", S, json_body={
        "source_id": 99999998, "target_id": 99999999, "edge_type": "x"})
    rec("graph", "POST", "/memory/graph/edge(nonexistent)", r.status_code, "n/a", "nonexistent nodes")
    if r.status_code >= 500:
        FAILURES.append("POST graph edge nonexistent -> 500")
    r = call("GET", f"/memory/graph/path/{n1}/99999999", S)
    rec("graph", "GET", "/memory/graph/path(nonexistent)", r.status_code, "n/a", "no path")
    if r.status_code >= 500:
        FAILURES.append("GET graph path nonexistent -> 500")
    r = call("POST", "/memory/graph/edge/99999999/strengthen", S)
    rec("graph", "POST", "/memory/graph/edge/99999999/strengthen", r.status_code, "n/a", "nonexistent edge")
    if r.status_code >= 500:
        FAILURES.append("POST graph strengthen 99999999 -> 500")
    r = call("GET", "/memory/graph/node/99999999/connections", S)
    rec("graph", "GET", "/memory/graph/node/99999999/connections", r.status_code, "n/a", "nonexistent node")

    # cleanup
    if eid:
        r = call("DELETE", f"/memory/graph/edge/{eid}", S)
        rec("graph", "DELETE", f"/memory/graph/edge/{eid}", r.status_code, "yes")
    r = call("DELETE", "/memory/graph/edge/99999999", S)
    rec("graph", "DELETE", "/memory/graph/edge/99999999", r.status_code, "n/a", "nonexistent")
    if r.status_code >= 500:
        FAILURES.append("DELETE graph edge 99999999 -> 500")

    return {"n1": n1, "n2": n2}


# --------------------------------------------------------------- phase search
def phase_search(epid, semid):
    # GET /memory/search (document/RAG search)
    r = call("GET", "/memory/search", S, params={"query": MARK, "max_results": 5})
    d = check("search", "GET", "/memory/search", r)
    r = call("POST", "/memory/search", S, json_body={"query": MARK, "max_results": 5})
    d = check("search", "POST", "/memory/search", r)
    r = call("POST", "/memory/search", S, json_body={"query": ""})
    rec("search", "POST", "/memory/search(invalid)", r.status_code, "n/a", "empty query")
    if r.status_code >= 500:
        FAILURES.append("POST /memory/search empty -> 500")

    # POST /memory/search/answer
    r = call("POST", "/memory/search/answer", S, json_body={"query": f"what does {MARK} refer to?"})
    d = check("search", "POST", "/memory/search/answer", r)
    r = call("POST", "/memory/search/answer", S, json_body={"query": "x", "max_results": 999})
    rec("search", "POST", "/memory/search/answer(invalid)", r.status_code, "n/a", "max_results>50")
    if r.status_code >= 500:
        FAILURES.append("POST search/answer invalid -> 500")

    # cortex-search
    r = call("GET", "/memory/cortex-search", S, params={"query": "postgres port"})
    d = check("cortex-search", "GET", "/memory/cortex-search", r,
              "yes" if MARK in r.text else "no", f"count={j(r).get('count')}")
    r = call("GET", "/memory/cortex-search", S, params={"query": MARK, "memory_type": "semantic"})
    d = check("cortex-search", "GET", "/memory/cortex-search?type", r,
              "yes" if MARK in r.text else "no", f"count={j(r).get('count')}")
    r = call("GET", "/memory/cortex-search", S, params={"query": "x", "memory_type": "bogus"})
    rec("cortex-search", "GET", "/memory/cortex-search(invalid)", r.status_code, "n/a", "bad memory_type")
    if r.status_code >= 500:
        FAILURES.append("GET cortex-search bad type -> 500")

    r = call("GET", "/memory/cortex-search/importance", S, params={"min_importance": 0.1})
    d = check("cortex-search", "GET", "/memory/cortex-search/importance", r)
    r = call("GET", "/memory/cortex-search/recency", S)
    d = check("cortex-search", "GET", "/memory/cortex-search/recency", r,
              "yes" if MARK in r.text else "no")

    # related needs a graph node for the memory
    r = call("GET", "/memory/cortex-search/related", S,
             params={"memory_type": "episodic", "memory_id": epid})
    d = check("cortex-search", "GET", "/memory/cortex-search/related", r)
    r = call("GET", "/memory/cortex-search/related", S,
             params={"memory_type": "episodic", "memory_id": 99999999})
    d = check("cortex-search", "GET", "/memory/cortex-search/related(missing)", r,
              "yes" if j(r).get("count") == 0 else "no", f"count={j(r).get('count')}")
    r = call("GET", "/memory/cortex-search/related", S,
             params={"memory_type": "bogus", "memory_id": 1})
    rec("cortex-search", "GET", "/memory/cortex-search/related(invalid)", r.status_code, "n/a", "bad type")
    if r.status_code >= 500:
        FAILURES.append("GET cortex-search/related bad type -> 500")


# ----------------------------------------------------------------- phase ctx
def phase_ctx():
    # preferences — POST is not in spec (only GET/PUT). Test PUT.
    body = {"kind": "style", "key": f"{MARK.lower()}_code_style", "value": "The user prefers dark vim themes"}
    r = call("PUT", "/memory/context/preferences", S, json_body=body)
    d = check("context", "PUT", "/memory/context/preferences", r,
              "yes" if MARK.lower() in r.text else "no", f"id={j(r).get('id')}")
    pid = d.get("id") if isinstance(d, dict) else None

    r = call("GET", "/memory/context/preferences", S)
    d = check("context", "GET", "/memory/context/preferences", r,
              "yes" if MARK.lower() in r.text else "no")

    # POST (per brief) — check whether it exists
    r = call("POST", "/memory/context/preferences", S, json_body=body)
    rec("context", "POST", "/memory/context/preferences", r.status_code, "n/a",
        "POST not in OpenAPI (405 expected)")
    if r.status_code >= 500:
        FAILURES.append(f"POST /memory/context/preferences -> {r.status_code}")

    if pid:
        r = call("PATCH", f"/memory/context/preferences/{pid}", S, json_body={"value": "updated value marker ZEBRAFISH2"})
        d = check("context", "PATCH", f"/memory/context/preferences/{pid}", r,
                  "yes" if "updated value" in r.text else "no")
        r = call("DELETE", f"/memory/context/preferences/{pid}", S)
        d = check("context", "DELETE", f"/memory/context/preferences/{pid}", r, "yes")
        r = call("GET", "/memory/context/preferences", S, params={"active_only": False})
        d = check("context", "GET", "/memory/context/preferences(incl inactive)", r,
                  "yes" if any(p.get("id") == pid and p.get("is_active") is False for p in (j(r) or [])) else "no",
                  "soft-delete visible")

    r = call("PUT", "/memory/context/preferences", S, json_body={"kind": "bogus", "key": "k", "value": "v"})
    rec("context", "PUT", "/memory/context/preferences(invalid)", r.status_code, "n/a", "bad kind")
    if r.status_code >= 500:
        FAILURES.append("PUT preferences bad kind -> 500")
    r = call("PATCH", "/memory/context/preferences/99999999", S, json_body={"value": "x"})
    rec("context", "PATCH", "/memory/context/preferences/99999999", r.status_code, "n/a", "nonexistent")
    if r.status_code >= 500:
        FAILURES.append("PATCH preferences 99999999 -> 500")
    r = call("DELETE", "/memory/context/preferences/99999999", S)
    rec("context", "DELETE", "/memory/context/preferences/99999999", r.status_code, "n/a", "nonexistent")
    if r.status_code >= 500:
        FAILURES.append("DELETE preferences 99999999 -> 500")

    # preview
    r = call("GET", "/memory/context/preview", S, params={"query": f"what do you know about {MARK}?"})
    d = check("context", "GET", "/memory/context/preview", r)
    r = call("GET", "/memory/context/preview", S)
    rec("context", "GET", "/memory/context/preview(invalid)", r.status_code, "n/a", "missing query")
    if r.status_code >= 500:
        FAILURES.append("GET context/preview no query -> 500")


# --------------------------------------------------------------- phase know
def phase_know():
    for p in ("/memory/knowledge/stats", "/memory/knowledge/health", "/memory/knowledge/retrieval-metrics"):
        r = call("GET", p, S)
        d = check("knowledge", "GET", p, r)
        if r.status_code >= 500:
            FAILURES.append(f"GET {p} -> {r.status_code}")


# -------------------------------------------------------------- phase forget
def phase_forget():
    r = call("GET", "/memory/forget/stats", S)
    d = check("forget", "GET", "/memory/forget/stats", r)
    r = call("POST", "/memory/forget", S)
    d = check("forget", "POST", "/memory/forget", r)
    if r.status_code >= 500:
        FAILURES.append(f"POST /memory/forget -> {r.status_code}")


# ----------------------------------------------------------------- phase job
def phase_job():
    r = call("POST", "/memory/bulk-embed", S, json_body={"entry_ids": [1, 2, 3]})
    d = check("job", "POST", "/memory/bulk-embed", r)
    r = call("POST", "/memory/bulk-embed", S, json_body={"entry_ids": []})
    rec("job", "POST", "/memory/bulk-embed(invalid)", r.status_code, "n/a", "empty list")
    if r.status_code >= 500:
        FAILURES.append("POST bulk-embed empty -> 500")

    r = call("POST", "/memory/scan-repo", S, json_body={"repo_path": "/tmp"})
    d = check("job", "POST", "/memory/scan-repo", r)
    r = call("POST", "/memory/scan-repo", S, json_body={})
    rec("job", "POST", "/memory/scan-repo(invalid)", r.status_code, "n/a", "missing repo_path")
    if r.status_code >= 500:
        FAILURES.append("POST scan-repo missing path -> 500")


# ------------------------------------------------------------------ phase iso
def phase_iso():
    """Cross-user isolation: try to read/modify another user's rows."""
    # find a row belonging to another user
    r = call("GET", "/memory/episodic", S, params={"limit": 100})
    d = j(r)
    others = [m for m in (j(r).get("memories") or []) if m.get("user_id") != 14]
    print(f"   (episodic rows visible to us: {len(j(r).get('memories') or [])}, non-14: {len(others)})")
    if others:
        oid = others[0]["id"]
        r = call("GET", f"/memory/episodic/{oid}", S)
        rec("iso", "GET", f"/memory/episodic/{oid}(other user)", r.status_code, "yes",
            f"should be 404, got {r.status_code}")
        if r.status_code != 404:
            FAILURES.append(f"ISO: GET other-user episodic {oid} -> {r.status_code}")
    else:
        rec("iso", "GET", "other-user episodic", "n/a", "n/a", "no other-user rows visible")

    # Graph: does /graph/node/{id}/connections leak other users' nodes?
    r = call("GET", "/memory/graph/stats", S)
    d = j(r)
    print(f"   (graph stats: {json.dumps(d)[:200]})")

    # context preferences of other user
    r = call("GET", "/memory/context/preferences", S, params={"active_only": False})
    d = j(r)
    others = [p for p in d if p.get("id") and p.get("kind") and "user_id" not in p]
    print(f"   (preferences visible: {len(d)})")


PHASES = {
    "crud": phase_crud, "working": phase_working, "graph": phase_graph,
    "search": phase_search, "ctx": phase_ctx, "know": phase_know,
    "forget": phase_forget, "job": phase_job, "iso": phase_iso,
}


def main():
    args = sys.argv[1:] or ["crud"]
    # prime csrf
    r = call("GET", "/auth/me", S)
    print("auth/me ->", r.status_code)
    ids = {}
    for name in args:
        print(f"\n===== PHASE {name} =====")
        if name in ("graph", "search"):
            ids = phase_crud()
        fn = PHASES[name]
        try:
            if name == "graph":
                phase_graph(ids.get("epid"), ids.get("semid"))
            elif name == "search":
                phase_search(ids.get("epid"), ids.get("semid"))
            else:
                fn()
        except SystemExit:
            raise
        except Exception as e:
            import traceback
            print(f"!! PHASE {name} EXCEPTION: {type(e).__name__}: {e}")
            traceback.print_exc()
            FAILURES.append(f"phase {name} exception: {e}")

    print("\n===== SUMMARY =====")
    for row in RESULTS:
        print(f"{row[0]:14s} {row[1]:6s} {row[2]:58s} {row[3]:>5} persist={row[4]} {row[5]}")
    if FAILURES:
        print("\n===== PROBLEMS =====")
        for f in FAILURES:
            print(" -", f)


if __name__ == "__main__":
    main()
