"""Minimal stdlib-ish HTTP client for E2E product validation.

Persists cookies to disk so auth survives across separate script runs.
Usage:  uv run python testing/e2e/client.py <command> [args...]
"""

from __future__ import annotations

import json
import os
import sys
import time

import requests

BASE = os.environ.get("CORTEX_BASE", "http://localhost:8000")
API = f"{BASE}/api/v1"
HERE = os.path.dirname(os.path.abspath(__file__))
CREDS_FILE = os.path.join(HERE, ".creds")
COOKIE_FILE = os.path.join(HERE, ".cookies")
LOG_FILE = os.path.join(HERE, ".calls.log")

CREDS = {
    "username": "e2e_qa_20261123",
    "password": "QaTest!20261123x",
    "confirm_password": "QaTest!20261123x",
    "full_name": "E2E QA Tester",
    "nickname": "E2E",
    "vault_password": "QaTest!20261123x",
}


def login(username: str, password: str, s: requests.Session | None = None, tries: int = 6):
    """Log in, waiting out the auth rate limit (10 credential calls/min/IP)."""
    s = s or session()
    r = None
    for attempt in range(tries):
        r = call("POST", "/auth/login", s, json_body={"username": username, "password": password})
        if r.status_code != 429 or attempt == tries - 1:
            return r
        time.sleep(12)
    return r


def session() -> requests.Session:
    s = requests.Session()
    if os.path.exists(COOKIE_FILE):
        try:
            for c in json.load(open(COOKIE_FILE)):
                s.cookies.set(c["name"], c["value"], domain=c.get("domain", ""), path=c.get("path", "/"))
        except Exception:
            pass
    return s


def save_cookies(s: requests.Session) -> None:
    out = [
        {"name": c.name, "value": c.value, "domain": c.domain, "path": c.path}
        for c in s.cookies
    ]
    with open(COOKIE_FILE, "w") as fh:
        json.dump(out, fh)


def call(
    method: str,
    path: str,
    s: requests.Session | None = None,
    json_body=None,
    params=None,
    files=None,
    data=None,
    base: str = API,
    timeout: int = 120,
    expect: int | list[int] | None = None,
    stream: bool = False,
):
    s = s or session()
    url = path if path.startswith("http") else f"{base}{path}"
    hdrs = {}
    if method.upper() not in ("GET", "HEAD", "OPTIONS"):
        csrf = s.cookies.get("cortex_csrf")
        if csrf:
            hdrs["X-CSRF-Token"] = csrf
    r = s.request(
        method,
        url,
        json=json_body,
        params=params,
        files=files,
        data=data,
        headers=hdrs,
        timeout=timeout,
        stream=stream,
    )
    # Access token expired — refresh once and retry (mirrors the frontend).
    if r.status_code == 401 and not path.startswith("/auth/"):
        s.post(
            f"{API}/auth/refresh",
            json={},
            headers={"Content-Type": "application/json"},
            timeout=30,
        )
        hdrs2 = dict(hdrs)
        csrf = s.cookies.get("cortex_csrf")
        if csrf:
            hdrs2["X-CSRF-Token"] = csrf
        r = s.request(
            method,
            url,
            json=json_body,
            params=params,
            files=files,
            data=data,
            headers=hdrs2,
            timeout=timeout,
            stream=stream,
        )
    entry = {
        "method": method,
        "url": url,
        "status": r.status_code,
    }
    if not stream:
        try:
            entry["body"] = r.json()
        except Exception:
            entry["body"] = r.text[:2000]
    else:
        entry["body"] = "<streamed>"
    with open(LOG_FILE, "a") as fh:
        fh.write(json.dumps(entry, default=str) + "\n")
    if expect is not None:
        codes = expect if isinstance(expect, list) else [expect]
        if r.status_code not in codes:
            print(f"!! {method} {url} -> {r.status_code} (expected {codes})")
            print(json.dumps(entry["body"], indent=2, default=str)[:3000])
            raise SystemExit(1)
    save_cookies(s)
    return r


def brief(r, n=600):
    try:
        t = json.dumps(r.json(), default=str)
    except Exception:
        t = r.text
    return t[:n]


if __name__ == "__main__":
    cmd = sys.argv[1]
    s = session()
    if cmd == "register":
        r = call("POST", "/auth/register", s, json_body=CREDS, expect=[200, 201])
        print(r.status_code, brief(r))
    elif cmd == "login":
        r = call(
            "POST",
            "/auth/login",
            s,
            json_body={"username": CREDS["username"], "password": CREDS["password"]},
        )
        print(r.status_code, brief(r))
    elif cmd == "me":
        r = call("GET", "/auth/me", s)
        print(r.status_code, brief(r))
    elif cmd == "get":
        r = call("GET", sys.argv[2], s, params=json.loads(sys.argv[3]) if len(sys.argv) > 3 else None)
        print(r.status_code, brief(r, 3000))
    elif cmd == "post":
        body = json.loads(sys.argv[3]) if len(sys.argv) > 3 else None
        r = call("POST", sys.argv[2], s, json_body=body)
        print(r.status_code, brief(r, 3000))
    else:
        raise SystemExit(f"unknown cmd {cmd}")
